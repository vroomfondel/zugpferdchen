"""Storage of seller and customer profiles as JSON files."""

import json
import os
import re
import tempfile
from pathlib import Path

from zugpferdchen.invoice import Buyer, JsonValue, Party, Seller

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def slugify(text: str) -> str:
    """Turn a name into a file-name-safe slug.

    Args:
        text: Arbitrary name.

    Returns:
        A slug of at most 60 characters, or ``profil`` if nothing usable remains.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().translate(UMLAUTS)).strip("-")
    return slug[:60].rstrip("-") or "profil"


class ProfileStore[T: Party]:
    """Directory of profiles of one party type, one JSON file per slug.

    Attributes:
        directory: Folder holding the profile files.
        kind: Party class of the stored profiles.
    """

    def __init__(self, directory: Path, kind: type[T]) -> None:
        """Create a store; the directory is only created on the first save.

        Args:
            directory: Folder holding the profile files.
            kind: Party class of the stored profiles.
        """
        self.directory = directory
        self.kind = kind

    def _path(self, slug: str) -> Path:
        """Return the file path of a slug, raising KeyError for an invalid one."""
        if not SLUG.fullmatch(slug):
            raise KeyError(slug)
        return self.directory / f"{slug}.json"

    def get(self, slug: str) -> T:
        """Load one profile.

        Args:
            slug: Profile identifier.

        Returns:
            The stored profile.

        Raises:
            KeyError: If the slug is invalid or there is no readable profile for it.
        """
        try:
            data: JsonValue = json.loads(self._path(slug).read_text(encoding="utf-8"))
        except OSError, ValueError:
            raise KeyError(slug) from None
        if not isinstance(data, dict):
            raise KeyError(slug)
        return self.kind.from_mapping(data)

    def all(self) -> dict[str, T]:
        """Load all readable profiles.

        Returns:
            Profiles by slug, ordered by name ignoring case.
        """
        found: dict[str, T] = {}
        for path in self.directory.glob("*.json"):
            try:
                found[path.stem] = self.get(path.stem)
            except KeyError:
                continue
        return dict(sorted(found.items(), key=lambda item: item[1].name.lower()))

    def has_name(self, name: str) -> bool:
        """Tell whether a profile of this name exists, ignoring case.

        Args:
            name: Profile name.

        Returns:
            True if there is one.
        """
        return any(profile.name.casefold() == name.casefold() for profile in self.all().values())

    def free_slug(self, name: str) -> str:
        """Find the slug under which a profile of this name can be saved.

        Args:
            name: Profile name.

        Returns:
            A slug that is unused or already belongs to a profile of the same name.
        """
        base = slugify(name)
        slug, counter = base, 2
        while self._path(slug).exists():
            try:
                if self.get(slug).name.casefold() == name.casefold():
                    break
            except KeyError:
                pass
            slug, counter = f"{base}-{counter}", counter + 1
        return slug

    def save(self, profile: T, slug: str = "") -> str:
        """Write a profile, atomically replacing an existing file.

        Args:
            profile: Profile to store.
            slug: Target identifier; derived from the name if empty.

        Returns:
            The slug used.

        Raises:
            KeyError: If the slug is invalid.
            OSError: If the file cannot be written.
        """
        slug = slug or self.free_slug(profile.name)
        path = self._path(slug)
        self.directory.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(profile.to_dict(), stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return slug

    def delete(self, slug: str) -> None:
        """Delete a profile if it exists.

        Args:
            slug: Profile identifier.

        Raises:
            KeyError: If the slug is invalid.
        """
        self._path(slug).unlink(missing_ok=True)


def stores(data_dir: Path) -> dict[str, ProfileStore[Seller | Buyer]]:
    """Create the seller and customer stores.

    Args:
        data_dir: Base data directory.

    Returns:
        The stores under the keys ``sellers`` and ``customers``.
    """
    return {
        "sellers": ProfileStore(data_dir / "sellers", Seller),
        "customers": ProfileStore(data_dir / "customers", Buyer),
    }
