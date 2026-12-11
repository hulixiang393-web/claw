"""源检测 CLI。

用法（在仓库根目录执行）：

    # 全部源，内容层（小说出正文 / 漫画出图 / 视频出流）
    python -m tools.source_check.run --all --stage content --proxy http://127.0.0.1:65532

    # 深抽检（多章正文、逐图魔数、HLS 主→子→首分片）
    python -m tools.source_check.run --all --stage deep --proxy http://127.0.0.1:65532

    # 只看视频源，串行（默认就是串行；并发会让代理抖，失败多为假失败）
    python -m tools.source_check.run --type video --stage deep --proxy http://127.0.0.1:65532

    # 单个/多个源
    python -m tools.source_check.run --ids acgxmh,dm5,rouvideo --stage deep

    # 三阶段全跑
    python -m tools.source_check.run --all --stage list+content+deep

    # 看登记表里有谁、各自记了哪些已知问题
    python -m tools.source_check.run --show-registry

也可以直接 `python tools\\source_check\\run.py ...`（脚本会自动把仓库根加进 sys.path）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.source_check import core  # noqa: E402


def _all_prefer_proxy(ids, types) -> bool:
    """选中的源是否都自带代理偏好（transports.prefer_proxy）。

    都声明了就不必再提示 --proxy：框架会按源配置直接走系统代理，不先试直连
    （见 framework/http.py 的 note_proxy_preferred）。
    """
    try:
        chosen = core.pick_sources(core.registry(), ids, types)
        if not chosen:
            return False
        by_id = {s.source_id: s for s in core.load_sources(chosen)}
        flags = [
            bool((by_id[sid].transports() or {}).get("prefer_proxy"))
            for sid in chosen
            if sid in by_id
        ]
        return bool(flags) and len(flags) == len(chosen) and all(flags)
    except Exception:  # noqa: BLE001 —— 判断失败就按「没有代理偏好」处理
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description="源检测：列表 / 内容层 / 深抽检")
    ap.add_argument("--ids", default="", help="逗号分隔的源 id")
    ap.add_argument("--all", action="store_true", help="全部已登记源")
    ap.add_argument("--type", default="", help="novel|comic|video（逗号分隔可多选）")
    ap.add_argument("--stage", default="content",
                    help="list|content|deep，可用 + 组合（默认 content）")
    ap.add_argument("--proxy", default="", help="显式代理，如 http://127.0.0.1:65532")
    ap.add_argument("--threads", type=int, default=1,
                    help="并发数（默认 1；>1 会让代理抖动，失败多为假失败）")
    ap.add_argument("--timeout", type=float, default=75.0)
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("--save-html", action="store_true", help="保存列表页快照（排障用）")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--show-registry", action="store_true", help="打印登记表后退出")
    ap.add_argument("--regen", default="",
                    help="用已有 check-*.json 重新生成 markdown 报告（不联网）")
    args = ap.parse_args()

    if args.regen:
        path = Path(args.regen)
        if not path.exists():
            print(f"[error] 找不到 {path}")
            return 2
        payload = json.loads(path.read_text(encoding="utf-8"))
        out = core.write_markdown(payload.get("records") or [],
                                  payload.get("started") or path.stem,
                                  payload.get("stages") or [])
        print(f"[done] {out}")
        return 0

    reg = core.registry()
    if args.show_registry:
        print(f"已登记 {len(reg)} 个源：")
        for sid in sorted(reg):
            spec = reg[sid]
            print(f"  {sid:<16}{spec.get('type',''):<6}"
                  f"chapters={spec['expect']['chapters']} "
                  f"samples={spec['expect']['samples']}")
            for q in spec.get("quirks") or ():
                print(f"      · {q}")
            for issue in spec.get("known_issues") or ():
                print(f"      ⚠ 已知站点侧：{issue.get('reason')}")
        return 0

    stages = [s.strip() for s in str(args.stage).replace(",", "+").split("+") if s.strip()]
    unknown = [s for s in stages if s not in core.STAGES]
    if unknown:
        print(f"[error] 未知阶段：{unknown}（可选 {core.STAGES}）")
        return 2
    ids = [i.strip() for i in args.ids.split(",") if i.strip()] or None
    types = [t.strip() for t in args.type.split(",") if t.strip()] or None
    if not ids and not args.all and not types:
        ap.error("请给 --ids / --all / --type 之一")
    if not args.proxy and not args.quiet:
        if not _all_prefer_proxy(ids, types):
            print("[warn] 未指定 --proxy：境外/成人站直连多会失败，"
                  "本机建议 --proxy http://127.0.0.1:65532")

    records = core.run(ids=ids, types=types, stages=stages,
                       proxy=args.proxy or None, timeout=args.timeout,
                       retries=args.retries, threads=max(1, args.threads),
                       save_html=args.save_html, quiet=args.quiet)
    if not records:
        return 1
    bad = [r for r in records if r["verdict"] == "FAIL"]
    for r in bad:
        stage = next((s for s in r["stages"].values() if s.get("verdict") == "FAIL"), {})
        print(f"  [FAIL] {r['source_id']:<16}{stage.get('stage',''):<8}"
              f"{str(stage.get('detail') or '')[:120]}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
