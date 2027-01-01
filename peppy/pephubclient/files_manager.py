import logging
import os
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pandas
import toml
import yaml

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

from .constants import CachedToken
from .exceptions import PEPExistsError, SignInNotWritableError

_LOGGER = logging.getLogger(__name__)


class FilesManager:
    @staticmethod
    @contextmanager
    def lock(path: str) -> Iterator[OSError | None]:
        """
        Hold a lock on a file, shared by every process and thread that uses it.

        The lock is on `<path>.lock`, because the file itself is replaced when
        it is written. The system drops the lock if the process dies.

        If the lock file cannot be opened, as in a read-only folder, the body
        still runs, so that a stored sign-in can be read there. It gets the
        error, and must not do anything that needs the lock.

        Args:
            path: The file to lock.

        Yields:
            None if the lock is held, else why it is not.
        """
        try:
            Path(os.path.dirname(path) or ".").mkdir(parents=True, exist_ok=True)
            lock_file = open(f"{path}.lock", "a")
        except OSError as err:
            _LOGGER.debug(f"Carrying on without a lock on '{path}': {err}")
            yield err
            return
        with lock_file as f:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_EX)
                yield None
                return
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:  # still locked after 10 seconds
                    continue
            try:
                yield None
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

    @staticmethod
    def save_token_data(path: str, token: CachedToken) -> None:
        """
        Save cached token data (tokens + base url) to provided path as TOML.

        Writes a temporary file and renames it over the old one, so a crash
        cannot leave a half-written file or lose a refreshed token. The file is
        readable by its owner only.

        Raises:
            SignInNotWritableError: The folder cannot be written.
        """
        fd, tmp_path = FilesManager._new_token_file(path)
        try:
            with os.fdopen(fd, "w") as f:
                toml.dump(token.model_dump(), f)
            os.replace(tmp_path, path)
        except BaseException:
            with suppress(FileNotFoundError):
                os.remove(tmp_path)
            raise

    @staticmethod
    def check_token_can_be_saved(path: str) -> None:
        """
        Check that `save_token_data` can write in the folder of this path.

        Raises:
            SignInNotWritableError: The folder cannot be written.
        """
        fd, tmp_path = FilesManager._new_token_file(path)
        os.close(fd)
        os.remove(tmp_path)

    @staticmethod
    def _new_token_file(path: str) -> tuple[int, str]:
        """Create an empty temporary file next to the token file."""
        folder = os.path.dirname(path) or "."
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            return tempfile.mkstemp(dir=folder, prefix=".jwt-", suffix=".tmp")
        except OSError as err:
            raise SignInNotWritableError(folder, err) from err

    @staticmethod
    def load_token_data(path: str) -> CachedToken:
        """
        Load cached token data from the TOML file.

        Returns defaults (signed out) if the file is missing or damaged.
        """
        try:
            with open(path, "r") as f:
                return CachedToken(**toml.load(f))
        except FileNotFoundError:
            pass
        except (ValueError, IndexError, TypeError):
            _LOGGER.warning(f"Ignoring a damaged PEPhub sign-in file: {path}")
        return CachedToken()

    @staticmethod
    def create_project_folder(
        parent_path: str,
        folder_name: str,
    ) -> str:
        """
        Create new project folder.

        Args:
            parent_path: Parent path to create folder in.
            folder_name: Folder name.

        Returns:
            The created folder path.
        """
        if parent_path:
            if not Path(parent_path).exists():
                raise OSError(
                    f"Parent path does not exist. Provided path: {parent_path}"
                )
        folder_path = os.path.join(parent_path or os.getcwd(), folder_name)
        Path(folder_path).mkdir(parents=True, exist_ok=True)
        return folder_path

    @staticmethod
    def save_yaml(config: dict, full_path: str, not_force: bool = False) -> None:
        FilesManager.check_writable(path=full_path, force=not not_force)
        with open(full_path, "w") as outfile:
            yaml.dump(config, outfile, default_flow_style=False)

    @staticmethod
    def save_pandas(
        df: pandas.DataFrame, full_path: str, not_force: bool = False
    ) -> None:
        FilesManager.check_writable(path=full_path, force=not not_force)
        df.to_csv(full_path, index=False)

    @staticmethod
    def file_exists(full_path: str) -> bool:
        return os.path.isfile(full_path)

    @staticmethod
    def delete_file_if_exists(filename: str) -> None:
        with suppress(FileNotFoundError):
            os.remove(filename)
            print(
                f"\033[38;5;11m{f'File was deleted successfully -> {filename}'}\033[0m"
            )

    @staticmethod
    def check_writable(path: str, force: bool = True) -> None:
        if not force and os.path.isfile(path):
            raise PEPExistsError(f"File already exists and won't be updated: {path}")

    @staticmethod
    def save_zip_file(files_dict: dict, file_path: str, force: bool = False) -> None:
        """
        Save zip file with provided files as dict.

        Args:
            files_dict: Dict with files to save, e.g. {"file1.txt": "file1 content"}.
            file_path: Filename to save zip file to.
            force: Overwrite file if it exists.
        """
        FilesManager.check_writable(path=file_path, force=force)
        with zipfile.ZipFile(
            file_path, mode="w", compression=zipfile.ZIP_DEFLATED
        ) as zf:
            for name, res in files_dict.items():
                zf.writestr(name, str.encode(res))
