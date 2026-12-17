"""Build the downloadable Chrome extension from the reviewed local source files."""
from pathlib import Path
import zipfile
import shutil

root = Path(__file__).resolve().parents[1]
output = root / "static/novel-importer-extension.zip"
copies=[root/'static/novel-translator-importer',root/'static/novel-importer-extension/novel-translator-importer']
with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for path in sorted((root / "browser-extension").rglob("*")):
        if path.is_file():
            for destination in copies:
                target=destination/path.relative_to(root/'browser-extension')
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(path,target)
            archive.write(path, "novel-translator-importer/" + path.relative_to(root / "browser-extension").as_posix())
print(output)
