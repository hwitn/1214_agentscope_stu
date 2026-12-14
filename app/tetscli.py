"""
制造企业生产运营多 Agent 协同分析系统

命令行入口。

支持两种运行模式：

1. 多 Agent 消息通信演示
   - 显式消息传递
   - MsgHub 广播通信
   - Sequential Pipeline 顺序管道

2. 多 Agent 任务编排演示
   - 创建多个专业 Agent
   - 查询生产订单业务数据
   - 执行生产运营分析
   - 并行执行专业 Agent 任务
   - 汇总分析结果
   - SQLite 持久化任务状态
   - 输出最终风险评估报告

注意：
本文件只负责命令行交互和模块组装。
具体业务逻辑、Agent 调用、通信机制和任务调度
分别由其他模块负责。
"""

import asyncio
import json
import sys

from typing import Any

from app.agent_factory import create_all_agents

from app.business_service import (
    ManufacturingBusinessService,
)

from app.communication import (
    explicit_message_communication,
    msghub_communication,
    sequential_communication,
)

from app.orchestrator import (
    ManufacturingOrchestrator,
)

from app.task_store import TaskStore


# =========================================================
# 1. 通用辅助函数
# =========================================================

async def async_input(prompt: str) -> str:
    """
    异步读取用户输入。

    使用 asyncio.to_thread 将阻塞式 input()
    放到工作线程中执行，避免阻塞事件循环。

    适合当前命令行交互场景。
    """

    return await asyncio.to_thread(
        input,
        prompt,
    )


def get_message_text(message: Any) -> str:
    """
    从 AgentScope 消息对象中提取文本。

    AgentScope 消息通常通过 get_text_content()
    获取文本内容。

    这里增加兼容处理：
    - AgentScope Msg 对象
    - 普通字符串
    - None
    - 其他无法直接识别的对象

    注意：
    该函数只负责展示，不修改 Agent 返回内容。
    """

    if message is None:
        return ""

    if isinstance(message, str):
        return message

    get_text_content = getattr(
        message,
        "get_text_content",
        None,
    )

    if callable(get_text_content):

        try:
            content = get_text_content()

            if content is not None:
                return str(content)

        except Exception as exc:
            return (
                f"[消息文本提取失败] {exc}\n"
                f"[原始消息] {message}"
            )

    return str(message)


def print_json(
        title: str,
        data: Any,
) -> None:
    """
    以格式化 JSON 的方式输出数据。

    default=str 用于兼容日期等非 JSON 原生类型。
    """

    print(f"\n{'=' * 65}")
    print(title)
    print("=" * 65)

    print(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )


def print_separator() -> None:
    """输出命令行分隔线。"""

    print("-" * 65)


# =========================================================
# 2. 第3课：多 Agent 消息通信
# =========================================================

async def run_communication_demo() -> None:
    """
    运行第3课：多 Agent 消息通信。

    本课程主要展示 AgentScope 的多 Agent 通信方式。

    注意：
    通信模式本身并不等于完整业务工作流。
    本课程重点是理解消息如何在多个 Agent 之间传递。
    """

    print_separator()
    print("第3课：多 Agent 消息通信")
    print_separator()

    # -----------------------------------------------------
    # 创建所有专业 Agent
    # -----------------------------------------------------

    print("\n正在初始化专业 Agent，请稍候...")

    agents = create_all_agents()

    required_agents = [
        "ProductionAgent",
        "InventoryAgent",
        "ProcurementAgent",
    ]

    # 检查 Agent 工厂是否成功创建必要 Agent。
    missing_agents = [
        name
        for name in required_agents
        if name not in agents
    ]

    if missing_agents:
        raise RuntimeError(
            f"Agent 工厂缺少必要 Agent：{missing_agents}"
        )

    print("专业 Agent 初始化完成。")

    # -----------------------------------------------------
    # 选择通信模式
    # -----------------------------------------------------

    while True:

        print("\n请选择通信模式：")

        print("1. 显式消息传递")
        print("2. MsgHub 广播通信")
        print("3. Sequential Pipeline 顺序管道")
        print("0. 返回主菜单")

        choice = (
            await async_input("请输入选项：")
        ).strip()

        if choice == "0":
            print("返回主菜单。")
            return

        # =================================================
        # 模式一：显式消息传递
        # =================================================

        if choice == "1":

            print_separator()
            print("通信模式一：显式消息传递")
            print_separator()

            print(
                "\n执行流程："
                "\nProductionAgent"
                "\n       ↓"
                "\nInventoryAgent"
            )

            print(
                "\n开始执行显式消息传递..."
            )

            result = await explicit_message_communication(
                agents["ProductionAgent"],
                agents["InventoryAgent"],
            )

            if result is not None:

                print(
                    "\n========== 通信返回结果 =========="
                )

                print(
                    get_message_text(result)
                )

            else:

                print(
                    "\n显式消息传递执行完成。"
                )

            return

        # =================================================
        # 模式二：MsgHub 广播通信
        # =================================================

        elif choice == "2":

            print_separator()
            print("通信模式二：MsgHub 广播通信")
            print_separator()

            print(
                "\n参与通信的 Agent："
                "\n1. ProductionAgent"
                "\n2. InventoryAgent"
                "\n3. ProcurementAgent"
            )

            print(
                "\n开始执行 MsgHub 通信..."
            )

            result = await msghub_communication(
                agents["ProductionAgent"],
                agents["InventoryAgent"],
                agents["ProcurementAgent"],
            )

            if result is not None:

                print(
                    "\n========== 通信返回结果 =========="
                )

                print(
                    get_message_text(result)
                )

            else:

                print(
                    "\nMsgHub 通信执行完成。"
                )

            return

        # =================================================
        # 模式三：Sequential Pipeline
        # =================================================

        elif choice == "3":

            print_separator()
            print("通信模式三：Sequential Pipeline")
            print_separator()

            print(
                "\n执行流程："
                "\nProductionAgent"
                "\n       ↓"
                "\nInventoryAgent"
                "\n       ↓"
                "\nProcurementAgent"
            )

            print(
                "\n开始执行顺序管道..."
            )

            result = await sequential_communication(
                agents["ProductionAgent"],
                agents["InventoryAgent"],
                agents["ProcurementAgent"],
            )

            print(
                "\n========== 顺序管道最终结果 =========="
            )

            print(
                get_message_text(result)
            )

            return

        else:

            print(
                "\n无效选项，请重新输入。"
            )


# =========================================================
# 3. 第4课：多 Agent 任务编排
# =========================================================

async def run_orchestration_demo() -> None:
    """
    运行第4课：多 Agent 任务编排。

    这一部分不只是演示消息传递。

    它将多个专业 Agent 组织成一个完整的生产运营
    分析工作流。

    核心执行过程：

        生产订单
           |
           v
        业务数据查询
           |
           v
        ProductionAgent
           |
           v
        InventoryAgent
        EquipmentAgent
        QualityAgent
           |
           v
        ProcurementAgent
           |
           v
        CoordinatorAgent
           |
           v
        最终风险评估报告

    实际执行顺序和依赖关系以 orchestrator.py 为准。
    """

    print_separator()
    print("第4课：多 Agent 任务编排")
    print_separator()

    # -----------------------------------------------------
    # 1. 创建 Agent
    # -----------------------------------------------------

    print("\n正在初始化专业 Agent...")

    agents = create_all_agents()

    required_agents = [
        "ProductionAgent",
        "InventoryAgent",
        "EquipmentAgent",
        "QualityAgent",
        "ProcurementAgent",
        "CoordinatorAgent",
    ]

    missing_agents = [
        name
        for name in required_agents
        if name not in agents
    ]

    if missing_agents:
        raise RuntimeError(
            f"Agent 工厂缺少必要 Agent：{missing_agents}"
        )

    print(
        f"成功创建 {len(agents)} 个专业 Agent。"
    )

    # -----------------------------------------------------
    # 2. 创建业务服务
    # -----------------------------------------------------

    print(
        "\n正在初始化制造企业业务服务..."
    )

    business_service = ManufacturingBusinessService()

    # -----------------------------------------------------
    # 3. 创建任务持久化服务
    # -----------------------------------------------------

    print(
        "\n正在初始化 SQLite 任务存储..."
    )

    task_store = TaskStore(
        db_path="data/workflow.sqlite",
    )

    # -----------------------------------------------------
    # 4. 创建工作流编排器
    # -----------------------------------------------------

    orchestrator = ManufacturingOrchestrator(
        agents=agents,
        business_service=business_service,
        task_store=task_store,
    )

    # -----------------------------------------------------
    # 5. 输入生产订单编号
    # -----------------------------------------------------

    print_separator()

    print("请输入需要分析的生产订单。")

    print(
        "默认订单：MO-20261201"
    )

    order_id = (
        await async_input(
            "\n请输入生产订单编号："
        )
    ).strip()

    if not order_id:
        order_id = "MO-20261201"

    print(
        f"\n当前分析订单：{order_id}"
    )

    # -----------------------------------------------------
    # 6. 执行工作流
    # -----------------------------------------------------

    print_separator()

    print("开始执行制造企业生产运营分析工作流...")

    print(
        "\n请等待各专业 Agent 完成分析。"
    )

    print(
        "执行期间请勿关闭程序。"
    )

    result = await orchestrator.run(
        order_id=order_id,
    )

    # -----------------------------------------------------
    # 7. 输出完整工作流结果
    # -----------------------------------------------------

    print_json(
        "工作流执行结果",
        result.to_dict(),
    )

    # -----------------------------------------------------
    # 8. 输出最终风险评估报告
    # -----------------------------------------------------

    print_separator()

    print("最终风险评估报告")

    print_separator()

    if result.final_report:

        print(result.final_report)

    else:

        print(
            "当前工作流没有生成最终风险评估报告。"
        )

    # -----------------------------------------------------
    # 9. 输出任务执行统计
    # -----------------------------------------------------

    print_separator()

    print("Agent 任务执行统计")

    print_separator()

    task_results = result.task_results

    total = len(task_results)

    succeeded = sum(
        1
        for task in task_results
        if task.status.value == "SUCCEEDED"
    )

    failed = sum(
        1
        for task in task_results
        if task.status.value == "FAILED"
    )

    skipped = sum(
        1
        for task in task_results
        if task.status.value == "SKIPPED"
    )

    print(f"任务总数：{total}")
    print(f"成功任务：{succeeded}")
    print(f"失败任务：{failed}")
    print(f"跳过任务：{skipped}")

    print(
        f"工作流最终状态：{result.status.value}"
    )

    # -----------------------------------------------------
    # 10. 从 SQLite 重新读取持久化结果
    # -----------------------------------------------------

    print_separator()

    print("验证 SQLite 持久化结果")

    print_separator()

    saved_workflow = task_store.get_workflow(
        result.workflow_id
    )

    if saved_workflow is None:

        print(
            "警告：数据库中没有找到当前工作流记录。"
        )

    else:

        print(
            "SQLite 工作流记录读取成功。"
        )

        print(
            f"工作流编号：{saved_workflow['workflow_id']}"
        )

        print(
            f"持久化状态：{saved_workflow['status']}"
        )

        print(
            f"持久化任务数：{len(saved_workflow['tasks'])}"
        )


# =========================================================
# 4. 主菜单
# =========================================================

async def main() -> None:
    """
    系统主入口。

    通过菜单选择不同课程演示内容。
    """

    while True:

        print("\n")

        print("=" * 65)

        print(
            "制造企业生产运营多 Agent 协同分析系统"
        )

        print("=" * 65)

        print("\n请选择运行模式：")

        print("1. 多 Agent 消息通信")
        print("2. 多 Agent 任务编排")
        print("0. 退出系统")

        choice = (
            await async_input(
                "\n请选择："
            )
        ).strip()

        # -------------------------------------------------
        # 退出
        # -------------------------------------------------

        if choice == "0":

            print(
                "\n退出制造企业多 Agent 协同分析系统。"
            )

            return

        # -------------------------------------------------
        # 第3课：消息通信
        # -------------------------------------------------

        elif choice == "1":

            try:

                await run_communication_demo()

            except KeyboardInterrupt:

                print(
                    "\n用户中断了当前通信演示。"
                )

            except Exception as exc:

                print(
                    "\n消息通信执行失败："
                )

                print(
                    f"{type(exc).__name__}: {exc}"
                )

        # -------------------------------------------------
        # 第4课：任务编排
        # -------------------------------------------------

        elif choice == "2":

            try:

                await run_orchestration_demo()

            except KeyboardInterrupt:

                print(
                    "\n用户中断了当前工作流。"
                )

            except Exception as exc:

                print(
                    "\n工作流执行失败："
                )

                print(
                    f"{type(exc).__name__}: {exc}"
                )

        # -------------------------------------------------
        # 无效选项
        # -------------------------------------------------

        else:

            print(
                "\n无效选项，请重新输入。"
            )


# =========================================================
# 5. Python 程序入口
# =========================================================

if __name__ == "__main__":

    try:

        asyncio.run(main())

    except KeyboardInterrupt:

        print(
            "\n程序已被用户终止。"
        )

        sys.exit(0)
