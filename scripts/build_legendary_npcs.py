"""将经审核的 chara_card_v2 与肖像打成随包种子（仅构建期依赖 Pillow）。

python scripts/build_legendary_npcs.py --cards-dir <卡包目录> --elminster-portrait <03肖像>
不修改源文件；保留完整 JSON，并生成 832×1216 WebP（quality=90、method=6）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.presets.library import BUILTIN_REVISION, parse_chara_card_v2  # noqa: E402

SLUGS = (
    "volo", "durnan", "elminster", "mordenkainen", "tasha", "laeral-silverhand",
    "vajra-safahr", "drizzt", "minsc-and-boo", "van-richten", "xanathar", "strahd", "fizban",
)


def unique_match(directory: Path, pattern: str) -> Path:
    matches = list(directory.glob(pattern))
    if len(matches) != 1:
        raise ValueError(f"预期一个文件：{directory / pattern}，实际 {len(matches)} 个")
    return matches[0]


def build(cards_dir: Path, elminster_portrait: Path) -> None:
    seed = ROOT / "backend/app/core/presets/seed"
    library = json.loads((seed / "library.json").read_text(encoding="utf-8"))
    characters, artifacts, manifest = [], {}, []
    for number, slug in enumerate(SLUGS, 1):
        character_id = f"legendary-{slug}"
        source_card = unique_match(cards_dir, f"{number:02}_*_chara_card_v2.json")
        raw_card = source_card.read_bytes()
        card = parse_chara_card_v2(raw_card.decode("utf-8"))
        source_portrait = elminster_portrait if number == 3 else unique_match(
            cards_dir / "人物肖像终稿", f"帷幕_立绘_传奇NPC_{number:02}_*.png"
        )
        raw_portrait = source_portrait.read_bytes()
        with Image.open(BytesIO(raw_portrait)) as image:
            if image.size != (832, 1216):
                raise ValueError(f"肖像尺寸不符：{source_portrait.name} {image.size}")
            output = BytesIO()
            image.convert("RGB").save(output, "WEBP", quality=90, method=6)
        portrait = output.getvalue()
        artifacts[f"cards/{character_id}.json"] = raw_card
        artifacts[f"portraits/{character_id}.webp"] = portrait
        characters.append({
            "id": character_id, "name": card["name"], "group": "community", "builtin": True,
            "description": card.get("description", ""), "note": "中文 DND 社区二创 · 传奇 NPC 卡包 v1.0",
            "source": "seed", "importedAt": None,
            "portrait": {"ext": "webp", "mimeType": "image/webp", "updatedAt": "2026-11-05T00:00:00Z"},
            "card": card,
        })
        manifest.append({
            "id": character_id, "name": card["name"], "sourceCard": source_card.name,
            "sourcePortrait": source_portrait.name,
            "cardSha256": hashlib.sha256(raw_card).hexdigest(),
            "sourcePortraitSha256": hashlib.sha256(raw_portrait).hexdigest(),
            "portraitSha256": hashlib.sha256(portrait).hexdigest(),
            "portraitBytes": len(portrait), "width": 832, "height": 1216,
        })
    community = next(group for group in library["groups"] if group["id"] == "community")
    community["characters"] = characters
    library["builtinRevision"] = BUILTIN_REVISION
    for relative, payload in artifacts.items():
        target = seed / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    for filename, document in (("library.json", library), ("manifest.json", {
        "revision": BUILTIN_REVISION, "portraitEncoding": "WebP quality=90 method=6",
        "characters": manifest,
    })):
        (seed / filename).write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Built {len(characters)} legendary NPCs; portraits {sum(x['portraitBytes'] for x in manifest):,} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cards-dir", type=Path, required=True)
    parser.add_argument("--elminster-portrait", type=Path, required=True)
    args = parser.parse_args()
    build(args.cards_dir, args.elminster_portrait)
