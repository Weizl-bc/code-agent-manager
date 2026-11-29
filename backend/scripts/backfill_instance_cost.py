"""按 events 表里的 result 帧重算实例累计费用/轮次 (回填历史数据).

费用落账缺失期间, result 帧照常进了 events 表, 只是没落到 instances 上 —— 账本还在,
重放即可还原。算术复用 Instance.apply_turn_result, 与在线落账同一套口径。

    python -m scripts.backfill_instance_cost            # 只对照, 不写库
    python -m scripts.backfill_instance_cost --apply    # 写库

连接参数取自 .env / 环境变量 (与后端同源), 因此默认指向当前配置的数据源。
"""

from __future__ import annotations

import argparse

from app.config.app_config import AppConfig
from app.models.instance import Instance
from app.storage.base import create_storage


def recompute(store, record: dict) -> Instance:
    """把一条实例记录的费用/轮次按 result 帧重放归零重算."""
    instance = Instance.from_dict(record)
    instance.total_cost_usd = 0.0
    instance.session_cost_usd = 0.0
    instance.num_turns = 0
    for event in store.query_events(instance.id):
        if event.get("type") != "result":
            continue
        instance.apply_turn_result(
            total_cost_usd=event.get("total_cost_usd"),
            num_turns=event.get("num_turns"),
        )
    return instance


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="写库 (默认只打印对照)")
    args = parser.parse_args()

    store = create_storage(
        AppConfig.DB_TYPE,
        db_path=AppConfig.DB_PATH,
        pg_conninfo=AppConfig.pg_conninfo(),
    )
    store.connect()
    if args.apply:
        applied = store.migrate()
        if applied:
            print(f"已应用迁移: {applied}")

    total = 0.0
    changed = 0
    for record in store.list_instances():
        instance = recompute(store, record)
        old_cost = float(record.get("total_cost_usd") or 0.0)
        old_turns = int(record.get("num_turns") or 0)
        total += instance.total_cost_usd
        if instance.total_cost_usd == old_cost and instance.num_turns == old_turns:
            continue
        changed += 1
        print(
            f"{instance.id[:8]} {instance.name}: "
            f"cost {old_cost:.4f} -> {instance.total_cost_usd:.4f}, "
            f"turns {old_turns} -> {instance.num_turns}"
        )
        if args.apply:
            store.upsert_instance(instance.to_dict())

    verb = "已写入" if args.apply else "待写入 (加 --apply 生效)"
    print(f"\n{changed} 个实例有变化, 合计 ${total:.4f} —— {verb}")
    store.close()


if __name__ == "__main__":
    main()