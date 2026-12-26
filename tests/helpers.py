import os
import shutil
import subprocess
import sys
import tempfile

# admin data (overrides, audit log) of every test lives in a throw-away folder, never in the repository
os.environ["PUMP_ADMIN_DATA_DIR"] = tempfile.mkdtemp(prefix="pump_admin_test_")
os.environ.pop("PUMP_ADMIN_USERS", None)
os.environ.pop("PUMP_ADMIN_USERS_FILE", None)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
PDF = os.path.join(ROOT, "references", "catalog", "Division 3", "CE-25-180-2900.pdf")
HAVE_POPPLER = shutil.which("pdftoppm") is not None
HAVE_OCR = shutil.which("tesseract") is not None
try:
    import pytesseract  # noqa: F401
except ImportError:
    HAVE_OCR = False

_img_dir = None


def image_copies():
    """PNG (200 dpi) and a small, compressed JPG (like a phone photo) made from the PDF. Built once."""
    global _img_dir
    if _img_dir is None:
        from PIL import Image
        _img_dir = tempfile.mkdtemp()
        subprocess.run(["pdftoppm", "-png", "-r", "200", "-f", "1", "-l", "1", PDF, os.path.join(_img_dir, "p")], check=True)
        png = os.path.join(_img_dir, "CE-25-180-2900.png")
        os.rename(os.path.join(_img_dir, "p-1.png"), png)
        im = Image.open(png).convert("RGB")
        w = 1080
        im.resize((w, int(im.height * w / im.width)), Image.LANCZOS).save(os.path.join(_img_dir, "phone.jpg"), quality=70)
    return os.path.join(_img_dir, "CE-25-180-2900.png"), os.path.join(_img_dir, "phone.jpg")


def make_library(layout):
    """layout = {"Division A": {"file.pdf": <source path or bytes>}, ...}. Returns the library folder."""
    root = tempfile.mkdtemp()
    for div, files in layout.items():
        os.makedirs(os.path.join(root, div), exist_ok=True)
        for name, src in files.items():
            dest = os.path.join(root, div, name)
            if isinstance(src, bytes):
                with open(dest, "wb") as f:
                    f.write(src)
            else:
                shutil.copyfile(src, dest)
    return root
