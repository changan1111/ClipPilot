"""Writes tests/baseline_v54.json: what the V5.4 planners produce for every scenario. Run ONCE against unmodified V5.4 code.
V6 must reproduce it exactly for One Block, Story Order (segments) and Auto Shots with strategy='v54'."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from newsedit_core.autocut import CutConfig, plan_auto_shots, plan_block_split, plan_story_order  # noqa: E402
from tests.scenarios import scenarios  # noqa: E402


def snap(plan):
    return {"mode": plan.mode, "segments": [[s.source, s.in_frame, s.out_frame] for s in plan.segments],
            "left_out": plan.left_out, "stats": plan.stats}


def build() -> dict:
    out, cfg = {}, CutConfig()
    for sc in scenarios():
        f, mats = sc["footage"], sc["footage"].materials()
        out[sc["name"]] = {
            "auto_v54_seed1": snap(plan_auto_shots(mats, sc["secs"], cfg, sc["quality"], sc["keeps"], f.probe, 1)),
            "auto_v54_seed7": snap(plan_auto_shots(mats, sc["secs"], cfg, sc["quality"], sc["keeps"], f.probe, 7)),
            "story_order": snap(plan_story_order(mats, sc["secs"], cfg, sc["keeps"])),
            "one_block": snap(plan_block_split(mats)),
        }
    return out


if __name__ == "__main__":
    target = Path(__file__).with_name("baseline_v54.json")
    target.write_text(json.dumps(build(), indent=1, sort_keys=True))
    print("wrote", target, "scenarios:", len(build()))
