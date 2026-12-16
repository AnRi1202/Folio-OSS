"""Check optional OCR dependencies without masking runtime failures."""
import shutil
import subprocess

INSTALL_GUIDE = (
    'OCRにはTesseractとeng/jpn言語データが必要です。Ubuntu/Debian: '
    'sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-jpn '
    '（Mac: brew install tesseract tesseract-lang）。導入後に再実行してください。'
)


class OCRUnavailable(RuntimeError):
    """Only a missing executable or language data makes OCR optional."""


def require_ocr():
    executable = shutil.which('tesseract')
    if executable is None:
        raise OCRUnavailable('Tesseractが見つかりません。' + INSTALL_GUIDE)
    result = subprocess.run(
        [executable, '--list-langs'], capture_output=True, text=True,
        timeout=10, check=True,
    )
    languages = set(result.stdout.splitlines()[1:])
    missing = {'eng', 'jpn'} - languages
    if missing:
        raise OCRUnavailable('OCR言語データ不足: ' + ', '.join(sorted(missing)) + '。' + INSTALL_GUIDE)
    return executable
