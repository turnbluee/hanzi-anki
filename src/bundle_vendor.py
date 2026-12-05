"""Упаковать офлайн-ресурсы Hanzi Writer из node_modules в assets/vendor/."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR_DIR = ROOT / "assets" / "vendor"
NODE_DATA_DIR = ROOT / "node_modules" / "hanzi-writer-data"
NODE_WRITER_DIR = ROOT / "node_modules" / "hanzi-writer"

# Фиксированная дата внутри ZIP для воспроизводимой сборки и стабильного SHA-256.
_FIXED_ZIP_TIME = (2020, 1, 1, 0, 0, 0)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundle_vendor(
    *,
    node_data_dir: Path = NODE_DATA_DIR,
    node_writer_dir: Path = NODE_WRITER_DIR,
    output_dir: Path = VENDOR_DIR,
) -> Path:
    writer_js = node_writer_dir / "dist" / "hanzi-writer.min.js"
    writer_pkg = node_writer_dir / "package.json"
    writer_license = node_writer_dir / "LICENSE"
    data_pkg = node_data_dir / "package.json"
    data_license = node_data_dir / "ARPHICPL.TXT"

    for required in (writer_js, writer_pkg, writer_license, data_pkg, data_license):
        if not required.is_file():
            raise FileNotFoundError(
                f"Не найден исходный ресурс {required}. Сначала выполните npm ci."
            )

    json_files = sorted(
        p for p in node_data_dir.glob("*.json")
        if p.name not in ("package.json", "all.json")
    )
    if not json_files:
        raise RuntimeError(f"В {node_data_dir} не найдены JSON-файлы иероглифов")

    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Копируем hanzi-writer.min.js и лицензии с нормализацией LF.
    writer_target = output_dir / "hanzi-writer.min.js"
    writer_bytes = writer_js.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
    writer_target.write_bytes(writer_bytes)

    writer_license_target = output_dir / "LICENSE-hanzi-writer.txt"
    writer_license_target.write_bytes(
        writer_license.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
    )
    data_license_target = output_dir / "LICENSE-hanzi-writer-data.txt"
    data_license_target.write_bytes(
        data_license.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
    )

    # 2. Создаём детерминированный ZIP-архив данных порядка черт.
    zip_target = output_dir / "hanzi-writer-data.zip"
    with zipfile.ZipFile(
        zip_target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as zf:
        for path in json_files:
            info = zipfile.ZipInfo(filename=path.name, date_time=_FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
        lic_info = zipfile.ZipInfo(filename="ARPHICPL.TXT", date_time=_FIXED_ZIP_TIME)
        lic_info.compress_type = zipfile.ZIP_DEFLATED
        lic_info.external_attr = 0o644 << 16
        zf.writestr(lic_info, data_license_target.read_bytes())

    writer_meta = json.loads(writer_pkg.read_text(encoding="utf-8"))
    data_meta = json.loads(data_pkg.read_text(encoding="utf-8"))

    manifest = {
        "hanzi_writer": {
            "name": writer_meta.get("name", "hanzi-writer"),
            "version": writer_meta.get("version", ""),
            "license": writer_meta.get("license", "MIT"),
            "file": writer_target.name,
            "sha256": _sha256_file(writer_target),
            "license_file": writer_license_target.name,
        },
        "hanzi_writer_data": {
            "name": data_meta.get("name", "hanzi-writer-data"),
            "version": data_meta.get("version", ""),
            "license": "Arphic Public License (ARPHICPL.TXT)",
            "file": zip_target.name,
            "character_count": len(json_files),
            "sha256": _sha256_file(zip_target),
            "license_file": data_license_target.name,
        },
    }
    manifest_target = output_dir / "manifest.json"
    manifest_target.write_bytes(
        (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    )
    return manifest_target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=VENDOR_DIR)
    args = parser.parse_args(argv)
    try:
        manifest_path = bundle_vendor(output_dir=args.output_dir)
    except (OSError, RuntimeError) as exc:
        print(f"Ошибка упаковки vendor-ресурсов: {exc}", file=sys.stderr)
        return 1
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    hw = data["hanzi_writer"]
    hwd = data["hanzi_writer_data"]
    print(
        f"Готово: {hw['file']} (v{hw['version']}), "
        f"{hwd['file']} (v{hwd['version']}, {hwd['character_count']} иероглифов)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
