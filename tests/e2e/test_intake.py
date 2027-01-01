"""M4.0 / M4.1: intake contracts, image preparation, prompt and the Claude back end (no network)."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from fdx_intake import (
    ClaudeIntake,
    IntakeError,
    IntakeInvalidOutput,
    IntakeRefused,
    RecordingIntake,
    ReplayIntake,
    build_request,
    colors_from_brief,
    load_brief,
    prepare_image,
)
from fdx_roundtrip import bodice_from_spec
from fdx_schema import GarmentSpec, ImageRole, IntakeResult, Parameter
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests/fixtures/intake"


@pytest.fixture(scope="module")
def parameters() -> list[Parameter]:
    spec = GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )
    return list(bodice_from_spec(spec).parameters)


@pytest.fixture
def brief_dir(tmp_path: Path) -> Path:
    shutil.copy(FIX / "brief_basic.json", tmp_path / "brief.json")
    img = Image.new("RGBA", (3000, 2000), (31, 58, 95, 255))
    img.paste((244, 233, 216, 0), (0, 0, 1000, 2000))  # transparent strip
    img.save(tmp_path / "front.png")
    return tmp_path


def recorded() -> dict[str, Any]:
    return json.loads((FIX / "replay_basic.json").read_text())


# ------------------------------------------------------------------ fake Messages API


def _msg(text: str, stop: str = "end_turn", model: str = "claude-sonnet-5-5", **kw: Any) -> Any:
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=200,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
        iterations=kw.get("iterations"),
    )
    return SimpleNamespace(
        model=model,
        stop_reason=stop,
        stop_details=kw.get("stop_details"),
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        usage=usage,
        _request_id="req_test",
    )


class FakeClient:
    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **params: Any) -> Any:
        self.calls.append(params)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


GOOD = json.dumps(recorded()["result"])


def _request(brief_dir: Path, parameters: list[Parameter]):
    brief, images = load_brief(brief_dir / "brief.json")
    return build_request(brief, images, colors_from_brief(brief), parameters)


# ------------------------------------------------------------------ contracts and inputs


def test_brief_and_result_contracts(brief_dir: Path) -> None:
    brief, images = load_brief(brief_dir / "brief.json")
    assert brief.colors[0].hex == "#1F3A5F" and images[0].role is ImageRole.FRONT
    bad = json.loads((brief_dir / "brief.json").read_text())
    bad["colors"].append({"hex": "#1f3a5f"})
    (brief_dir / "dup.json").write_text(json.dumps(bad))
    with pytest.raises(IntakeError, match="colors must be unique"):
        load_brief(brief_dir / "dup.json")

    IntakeResult.model_validate(recorded()["result"])
    schema = anthropic.transform_schema(IntakeResult)
    objects = [schema, *schema.get("$defs", {}).values()]
    for obj in objects:
        if obj.get("type") == "object":
            assert obj["additionalProperties"] is False
            assert set(obj["required"]) == set(obj["properties"])


def test_prepare_image(brief_dir: Path, tmp_path: Path) -> None:
    img = prepare_image(brief_dir / "front.png", ImageRole.FRONT)
    out = Image.open(io.BytesIO(img.data))
    assert out.format == "JPEG" and max(out.size) == 1568 and not out.getexif()
    assert out.getpixel((10, 10)) == pytest.approx((255, 255, 255), abs=3)  # alpha on white
    assert out.getpixel((1500, 10)) == pytest.approx((31, 58, 95), abs=3)

    photo = Image.new("RGB", (40, 20), (200, 10, 10))
    exif = photo.getexif()
    exif[0x0112] = 6  # rotate 90°
    exif[0x010F] = "SecretCam"
    photo.save(tmp_path / "p.jpg", exif=exif)
    rot = prepare_image(tmp_path / "p.jpg", ImageRole.DETAIL)
    assert rot.size == (20, 40) and b"SecretCam" not in rot.data

    Image.new("RGB", (4, 4)).save(tmp_path / "x.gif")
    (tmp_path / "bad.png").write_bytes(b"not an image")
    for name, msg in [("x.gif", "GIF format"), ("bad.png", "not a readable"), ("no.png", "read")]:
        with pytest.raises(IntakeError, match=msg):
            prepare_image(tmp_path / name, ImageRole.MOOD)


def test_build_request(brief_dir: Path, parameters: list[Parameter]) -> None:
    req = _request(brief_dir, parameters)
    kinds = [b["type"] for b in req.content]
    assert kinds == ["text", "image", "text"]
    text = req.content[-1]["text"]
    facts = json.loads(text.split("<facts>\n")[1].split("\n</facts>")[0])
    assert [p["name"] for p in facts["parameters"]] == [p.name for p in parameters]
    assert [c["id"] for c in facts["colors"]] == ["c1", "c2"]
    assert facts["colors"][1]["role"] == "choose"
    assert req.digest == _request(brief_dir, parameters).digest

    brief = json.loads((brief_dir / "brief.json").read_text())
    brief["text"] += " Longer sleeves."
    (brief_dir / "brief.json").write_text(json.dumps(brief))
    assert _request(brief_dir, parameters).digest != req.digest


# ------------------------------------------------------------------ Claude back end


def test_claude_request_shape(brief_dir: Path, parameters: list[Parameter]) -> None:
    client = FakeClient(_msg(GOOD))
    resp = ClaudeIntake(client=client).run(_request(brief_dir, parameters))
    p = client.calls[0]
    assert p["model"] == "claude-sonnet-5-5"
    assert p["fallbacks"] == "default" and p["betas"] == ["server-side-fallback-2026-07-01"]
    assert p["thinking"] == {"type": "adaptive"} and p["output_config"]["effort"] == "medium"
    assert p["output_config"]["format"]["type"] == "json_schema"
    assert resp.result == IntakeResult.model_validate(recorded()["result"])
    assert resp.attempts == 1 and resp.request_id == "req_test"
    assert resp.cost_usd == pytest.approx((1000 * 2 + 200 * 10) / 1e6)

    haiku = FakeClient(_msg(GOOD, model="claude-haiku-5-5"))
    ClaudeIntake(model="claude-haiku-5-5", client=haiku).run(_request(brief_dir, parameters))
    assert "fallbacks" not in haiku.calls[0]


def test_claude_retries_invalid_output(brief_dir: Path, parameters: list[Parameter]) -> None:
    client = FakeClient(_msg('{"name": "x"}'), _msg(GOOD))
    resp = ClaudeIntake(client=client).run(_request(brief_dir, parameters))
    assert resp.attempts == 2 and resp.usage.input_tokens == 2000

    cut = FakeClient(_msg(GOOD[:50], stop="max_tokens"), _msg(GOOD[:50], stop="max_tokens"))
    with pytest.raises(IntakeInvalidOutput, match="cut off"):
        ClaudeIntake(client=cut).run(_request(brief_dir, parameters))


def test_claude_refusal_and_errors(brief_dir: Path, parameters: list[Parameter]) -> None:
    req = _request(brief_dir, parameters)
    details = SimpleNamespace(category="general_harms", explanation="policy")
    refused = FakeClient(_msg("", stop="refusal", stop_details=details))
    with pytest.raises(IntakeRefused, match="general_harms") as e:
        ClaudeIntake(client=refused).run(req)
    assert e.value.category == "general_harms"

    response = httpx2.Response(401, request=httpx2.Request("POST", "https://api.anthropic.com"))
    auth = FakeClient(anthropic.AuthenticationError("bad key", response=response, body=None))
    with pytest.raises(IntakeError, match="ant auth login"):
        ClaudeIntake(client=auth).run(req)


def test_claude_fallback_cost(brief_dir: Path, parameters: list[Parameter]) -> None:
    def it(kind: str, model: str) -> Any:
        return SimpleNamespace(
            type=kind,
            model=model,
            input_tokens=1000,
            output_tokens=100,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
        )

    its = [it("message", "claude-sonnet-5-5"), it("fallback_message", "claude-sonnet-5")]
    client = FakeClient(_msg(GOOD, model="claude-sonnet-5", iterations=its))
    resp = ClaudeIntake(client=client).run(_request(brief_dir, parameters))
    assert resp.fallback_used and resp.served_model == "claude-sonnet-5"
    assert resp.cost_usd == pytest.approx(2 * (1000 * 2 + 100 * 10) / 1e6)


# ------------------------------------------------------------------ replay


def test_record_and_replay(brief_dir: Path, parameters: list[Parameter], tmp_path: Path) -> None:
    req = _request(brief_dir, parameters)
    path = tmp_path / "rec.json"
    live = RecordingIntake(ClaudeIntake(client=FakeClient(_msg(GOOD))), path).run(req)
    assert ReplayIntake(path, strict=True).run(req) == live

    # The fixture is a live recording for this exact brief and image (same digest).
    fixture = ReplayIntake(FIX / "replay_basic.json", strict=True).run(req)
    assert fixture.served_model == "claude-sonnet-5-5" and fixture.cost_usd
    brief = json.loads((brief_dir / "brief.json").read_text())
    brief["text"] += " Longer sleeves."
    (brief_dir / "brief.json").write_text(json.dumps(brief))
    with pytest.raises(IntakeError, match="different brief"):
        ReplayIntake(FIX / "replay_basic.json", strict=True).run(_request(brief_dir, parameters))
