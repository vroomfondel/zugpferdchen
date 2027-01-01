"""Application settings read from the environment."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Runtime configuration.

    Attributes:
        kosit_url: URL of the KoSIT validator.
        data_dir: Directory for stored data.
        max_upload_bytes: Upload size limit in bytes.
        gs_timeout: Ghostscript timeout in seconds.
    """

    kosit_url: str
    data_dir: Path
    max_upload_bytes: int
    gs_timeout: int

    @classmethod
    def from_env(cls) -> Settings:
        """Read the settings from environment variables, falling back to defaults.

        Returns:
            The settings.

        Raises:
            ValueError: If MAX_UPLOAD_MB or GS_TIMEOUT is not an integer.
        """
        return cls(
            kosit_url=os.environ.get("KOSIT_URL", "http://127.0.0.1:8082/"),
            data_dir=Path(os.environ.get("DATA_DIR", "/data")),
            max_upload_bytes=int(os.environ.get("MAX_UPLOAD_MB", "25")) * 1024 * 1024,
            gs_timeout=int(os.environ.get("GS_TIMEOUT", "120")),
        )
