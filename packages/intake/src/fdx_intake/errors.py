class IntakeError(Exception):
    """The brief could not be turned into an intake result. The message is for the designer."""


class IntakeRefused(IntakeError):
    def __init__(self, category: str | None, explanation: str | None) -> None:
        self.category = category
        what = f" ({category})" if category else ""
        super().__init__(
            f"the model declined the brief{what}" + (f": {explanation}" if explanation else "")
        )


class IntakeInvalidOutput(IntakeError):
    pass
