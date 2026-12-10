"""Escritura segura de archivos de salida."""
from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path


def atomic_write(path: str | os.PathLike, write: Callable[[str], None], *, backup: bool = False) -> str:
    """Escribe con `write(tmp)` en un temporal de la misma carpeta y lo mueve a `path` con os.replace.

    - Si `write` falla, el archivo anterior queda intacto (no se pierden las notas del usuario).
    - Si `path` es un symlink, se reemplaza el link, no el archivo al que apunta.
    - backup=True deja una copia del anterior en `<path>.bak`.
    """
    dest = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=dest.parent or ".")
    os.close(fd)
    try:
        write(tmp)
        if backup and dest.is_file() and not dest.is_symlink():
            # copy2 directo a <path>.bak seguiría un symlink plantado ahí; temporal + replace reemplaza el link.
            fd_b, bak_tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".bak.tmp", dir=dest.parent or ".")
            os.close(fd_b)
            try:
                shutil.copy2(dest, bak_tmp)
                os.replace(bak_tmp, f"{dest}.bak")
            except BaseException:
                Path(bak_tmp).unlink(missing_ok=True)
                raise
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return str(dest)
