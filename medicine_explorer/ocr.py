"""Offline package text recognition, loaded only on the capture page.

Windows uses its built-in OCR engine. Other platforms can use optional Tesseract.
"""
from functools import lru_cache
from pathlib import Path
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
from .config import ROOT, Settings


class OCRError(ValueError):
    pass


@lru_cache(maxsize=1)
def backend():
    if os.name == "nt":
        powershell = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if powershell.is_file():
            try:
                result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                         "-File", str(ROOT / "scripts/windows_ocr.ps1"), "-Check"],
                                        capture_output=True, encoding="utf-8", timeout=10,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode == 0 and "ready" in result.stdout:
                    return "windows", str(powershell)
            except (OSError, subprocess.TimeoutExpired):
                pass
    executable = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
    if importlib.util.find_spec("pytesseract") and executable and os.path.isfile(executable):
        return "tesseract", executable
    return None


def availability():
    return backend() is not None


def extract_text(file):
    engine = backend()
    if not engine:
        raise OCRError("No offline text-reading engine is available. You can paste the package text below instead.")
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with Image.open(file) as image:
            if image.width * image.height > 16_000_000:
                raise OCRError("Use an image smaller than 16 megapixels.")
            prepared = ImageOps.autocontrast(ImageOps.grayscale(ImageOps.exif_transpose(image)))
            prepared.thumbnail((2000, 2000))
        if engine[0] == "windows":
            scratch = Settings.from_env().prepare().runtime_dir / "ocr"
            scratch.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=scratch) as directory:
                path = Path(directory) / "package.png"
                prepared.save(path)
                result = subprocess.run([engine[1], "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                         "-File", str(ROOT / "scripts/windows_ocr.ps1"), "-ImagePath", str(path.resolve())],
                                        capture_output=True, encoding="utf-8", timeout=25,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode != 0:
                    raise OCRError("Windows could not read this image. Try a clearer photo or paste its text.")
                text = str(json.loads(result.stdout)["text"]).strip()
        else:
            import pytesseract
            pytesseract.pytesseract.tesseract_cmd = engine[1]
            text = pytesseract.image_to_string(prepared, config="--psm 6", timeout=20).strip()
    except OCRError:
        raise
    except (UnidentifiedImageError, OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired, Image.DecompressionBombError) as exc:
        raise OCRError("The package text could not be read. Try a clearer, smaller image or type the name.") from exc
    if not text:
        raise OCRError("No readable text was found. Try a clear photo of the printed medicine name.")
    return text[:5000]
