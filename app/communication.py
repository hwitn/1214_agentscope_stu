
"""
app/communication.py

制造企业多 Agent 通信模块。

适配版本：
    agentscope==2.0.13

本模块演示四种多 Agent 协作方式：

1. 显式消息传递
   ProductionAgent -> InventoryAgent

2. 广播式消息分发
   使用 Agent.observe() 实现应用层广播。

3. 顺序消息管道
   ProductionAgent -> InventoryAgent -> ProcurementAgent

4. AgentScope 原生 TeamPipeline
   CoordinatorAgent 作为 Leader，
   通过 TeamPipeline 组织专业 Agent 协作。

重要说明：

1. 不使用旧版 MsgHub、sequential_pipeline 等接口。
2. Agent.reply() 返回的原始 Msg 可能包含 ThinkingBlock。
3. 不允许将包含 ThinkingBlock 的原始 Msg 直接传给其他 Agent。
4. Agent 之间统一通过 UserMsg 传递纯文本。
5. Agent.observe() 只负责接收消息，不会自动触发模型调用。
"""

import asyncio
from typing import Any

from agentscope.agent import Agent
from agentscope.event import (
    ReplyEndEvent,
    TextBlockDeltaEvent,
)
from agentscope.message import (
    Msg,
    UserMsg,
)
from agentscope.pipeline import (
    TeamMember,
    TeamPipeline,
)


# ============================================================
# 1. 创建普通用户消息
# ============================================================

def make_user_message(content: str) -> UserMsg:
    """
    创建 AgentScope 2.x 用户消息。

    所有传给 Agent.reply() 的普通业务输入，
    都通过 UserMsg 进行包装。
    """

    if not isinstance(content, str):
        raise TypeError("消息内容必须是字符串。")

    content = content.strip()

    if not content:
        raise ValueError("消息内容不能为空。")

    return UserMsg(
        name="user",
        content=content,
    )


# ============================================================
# 2. 安全提取消息文本
# ============================================================

def get_message_text(message: Any) -> str:
    """
    安全提取 AgentScope 消息中的正式文本。

    重点：

    Agent.reply() 返回的 Msg 可能包含：

    - ThinkingBlock：模型思考内容
    - TextBlock：正式文本内容
    - 其他消息内容

    本函数通过 get_text_content() 提取文本，
    不直接读取原始 content，也不将 ThinkingBlock
    转换成普通文本。

    Args:
        message:
            Agent 返回的 Msg 或普通字符串。

    Returns:
        str:
            提取后的正式文本。
    """

    if message is None:
        return ""

    if isinstance(message, str):
        return message.strip()

    getter = getattr(
        message,
        "get_text_content",
        None,
    )

    if callable(getter):
        text = getter()

        if isinstance(text, str):
            return text.strip()

        return ""

    # 不使用 str(message) 作为兜底。
    # 因为直接字符串化原始 Msg，可能把内部消息结构
    # 或 ThinkingBlock 等内容带入下一个 Agent。
    return ""


# ============================================================
# 3. Agent 消息转换
# ============================================================

def convert_agent_result_to_user_message(
    result: Any,
    sender_name: str,
    receiver_name: str,
) -> UserMsg:
    """
    将一个 Agent 的原始回复转换为另一个 Agent
    可以安全接收的普通 UserMsg。

    这是本模块最重要的公共函数。

    错误示例：

        result = await production_agent.reply(request)

        # 不推荐：直接传递原始 Msg
        await inventory_agent.reply(result)

    正确示例：

        result = await production_agent.reply(request)

        message = convert_agent_result_to_user_message(
            result=result,
            sender_name="ProductionAgent",
            receiver_name="InventoryAgent",
        )

        await inventory_agent.reply(message)

    转换过程：

        原始 Agent Msg
              |
              v
        get_text_content()
              |
              v
        提取正式文本
              |
              v
        创建新的 UserMsg
              |
              v
        下一个 Agent

    注意：

        不传递 ThinkingBlock。
        不传递原始工具调用消息。
        不传递原始模型回复对象。
    """

    if not sender_name:
        raise ValueError("发送方 Agent 名称不能为空。")

    if not receiver_name:
        raise ValueError("接收方 Agent 名称不能为空。")

    # 1. 从原始回复中提取正式文本
    content = get_message_text(result)

    # 2. 检查结果是否有效
    if not content:
        raise ValueError(
            f"{sender_name} 没有返回有效的正式文本，"
            f"无法向 {receiver_name} 传递消息。"
        )

    # 3. 创建全新的普通用户消息
    message = UserMsg(
        name=sender_name,
        content=(
            f"以下是 {sender_name} 的专业分析结果。\n\n"
            f"请结合你自己的专业职责继续处理。\n\n"
            f"------------------------------\n"
            f"{content}\n"
            f"------------------------------"
        ),
    )

    return message


# ============================================================
# 4. 统一打印 Agent 结果
# ============================================================

def print_agent_result(
    title: str,
    result: Any,
) -> None:
    """
    统一打印 Agent 执行结果。
    """

    print(
        f"\n{'=' * 20} {title} {'=' * 20}"
    )

    text = get_message_text(result)

    if text:
        print(text)
    else:
        print("Agent 没有返回可显示的正式文本内容。")


# ============================================================
# 案例一：显式消息传递
# ============================================================

async def explicit_message_communication(
    production_agent: Agent,
    inventory_agent: Agent,
) -> dict[str, Msg]:
    """
    显式消息传递案例。

    业务场景：

        用户提出生产订单分析需求。

        第一步：
            ProductionAgent 分析生产订单。

        第二步：
            提取 ProductionAgent 的正式文本，
            转换为新的 UserMsg。

        第三步：
            InventoryAgent 接收转换后的消息，
            继续分析库存检查重点。

    通信流程：

        UserMsg
           |
           v
        ProductionAgent
           |
           v
        正式文本提取
           |
           v
        新 UserMsg
           |
           v
        InventoryAgent

    本案例的关键：

        开发者明确控制消息传递方向，
        同时控制 Agent 之间传递的消息格式。
    """

    # --------------------------------------------------------
    # 第一步：构造用户请求
    # --------------------------------------------------------

    request = make_user_message(
        """
请分析生产订单 MO-20261201。

当前需要检查以下物料：

MAT-1001：需求数量100个
MAT-1002：需求数量80个

请说明：

1. 当前生产订单需要关注哪些生产计划信息？
2. 库存检查需要重点关注哪些物料？
3. 库存 Agent 后续应该核实哪些数据？

注意：

当前只提供了物料需求数量，
并没有提供实际库存数据。

不要编造库存数量。
不要把待核实的数据描述为已经确认的数据。
        """
    )

    # --------------------------------------------------------
    # 第二步：调用 ProductionAgent
    # --------------------------------------------------------

    print("\n正在调用 ProductionAgent...")

    production_result = await production_agent.reply(
        request
    )

    print_agent_result(
        "ProductionAgent 分析结果",
        production_result,
    )

    # --------------------------------------------------------
    # 第三步：转换消息
    # --------------------------------------------------------

    print(
        "\n正在提取 ProductionAgent 正式分析文本..."
    )

    inventory_input = convert_agent_result_to_user_message(
        result=production_result,
        sender_name="ProductionAgent",
        receiver_name="InventoryAgent",
    )

    # --------------------------------------------------------
    # 第四步：InventoryAgent 接收消息
    # --------------------------------------------------------

    print(
        "\n正在将生产分析结果传递给 InventoryAgent..."
    )

    inventory_result = await inventory_agent.reply(
        inventory_input
    )

    print_agent_result(
        "InventoryAgent 分析结果",
        inventory_result,
    )

    # --------------------------------------------------------
    # 第五步：返回结果
    # --------------------------------------------------------

    return {
        "production": production_result,
        "inventory": inventory_result,
    }


# ============================================================
# 案例二：广播式消息分发
# ============================================================

async def broadcast_message(
    participants: list[Agent],
    message: Any,
) -> None:
    """
    将一条消息广播给多个 Agent。

    这是应用层实现的广播机制，不是旧版 MsgHub。

    MsgHub 负责消息共享  不负责决定业务流程

    实现原理：

        1. 接收消息和参与者列表。
        2. 检查消息类型和内容。
        3. 如果消息来自 Agent.reply()，
           先提取正式文本，再转换成 UserMsg。
        4. 为每个接收 Agent 创建独立的 UserMsg。
        5. 调用每个 Agent 的 observe()。

    注意：

        observe() 只负责接收消息，
        不会自动触发模型调用。

        后续需要调用 agent.reply(None)，
        才会让 Agent 基于已有上下文继续回复。
    """

    if not participants:
        raise ValueError(
            "广播参与者不能为空。"
        )

    # --------------------------------------------------------
    # 第一步：检查参与者
    # --------------------------------------------------------

    unique_participants: dict[str, Agent] = {}

    for agent in participants:

        if not isinstance(agent, Agent):
            raise TypeError(
                "广播参与者必须是 AgentScope Agent 对象。"
            )

        if not agent.name:
            raise ValueError(
                "广播参与者的 Agent 名称不能为空。"
            )

        unique_participants[agent.name] = agent

    agents = list(
        unique_participants.values()
    )

    # --------------------------------------------------------
    # 第二步：规范化广播消息
    # --------------------------------------------------------

    if isinstance(message, str):

        source_name = "user"
        message_text = message.strip()

    else:

        source_name = getattr(
            message,
            "name",
            "unknown_agent",
        )

        message_text = get_message_text(message)

    if not message_text:
        raise ValueError(
            "广播消息没有有效的正式文本，"
            "不能发送给参与者。"
        )

    # --------------------------------------------------------
    # 第三步：为每个 Agent 创建独立消息
    # --------------------------------------------------------

    async def observe_one(agent: Agent) -> None:
        """
        将规范化后的普通 UserMsg 发送给单个 Agent。

        每个 Agent 都获得一个新消息对象，
        避免直接共享原始 Agent 回复对象。
        """

        normalized_message = UserMsg(
            name=source_name,
            content=message_text,
        )

        await agent.observe(
            normalized_message
        )

    # --------------------------------------------------------
    # 第四步：并发广播
    # --------------------------------------------------------

    results = await asyncio.gather(
        *[
            observe_one(agent)
            for agent in agents
        ],
        return_exceptions=True,
    )

    # --------------------------------------------------------
    # 第五步：检查广播结果
    # --------------------------------------------------------

    errors = []

    for agent, result in zip(agents, results):

        if isinstance(result, BaseException):
            errors.append(
                f"{agent.name}: {result}"
            )

    if errors:
        raise RuntimeError(
            "部分 Agent 消息广播失败：\n"
            + "\n".join(errors)
        )


async def msghub_communication(
    production_agent: Agent,
    inventory_agent: Agent,
    procurement_agent: Agent,
) -> dict[str, Msg]:
    """
    广播式多 Agent 通信案例。

    为了兼容原有入口函数名称，
    保留 msghub_communication。

    但本实现不使用旧版 MsgHub，
    而是使用 Agent.observe() 构建应用层广播机制。

    业务场景：

        制造企业召开生产运营协调会议。

    参与者：

        ProductionAgent：
            负责生产计划分析。

        InventoryAgent：
            负责库存分析。

        ProcurementAgent：
            负责采购风险分析。

    通信过程：

        会议公告广播给所有参与者。

        ProductionAgent 发言
            -> InventoryAgent
            -> ProcurementAgent

        InventoryAgent 发言
            -> ProductionAgent
            -> ProcurementAgent

        ProcurementAgent 发言
            -> ProductionAgent
            -> InventoryAgent
    """

    participants = [
        production_agent,
        inventory_agent,
        procurement_agent,
    ]

    # --------------------------------------------------------
    # 第一步：创建会议公告
    # --------------------------------------------------------

    announcement = make_user_message(
        """
现在召开制造企业生产运营协调会议。

讨论主题：
生产订单 MO-20261201 的交付风险。

本次会议有三个专业 Agent 参加：

一、ProductionAgent
负责分析生产计划、计划产量和交付日期。

二、InventoryAgent
负责分析物料需求、可用库存和缺料风险。

三、ProcurementAgent
负责根据物料缺口分析采购风险。

请各 Agent 严格按照自己的专业职责参与讨论。

要求：

1. 不得编造业务数据。
2. 不得虚构采购交期。
3. 不得把建议描述成已经执行的操作。
4. 发现数据缺失时必须明确指出。
5. 不得越权修改业务系统数据。
        """
    )

    # --------------------------------------------------------
    # 第二步：广播会议公告
    # --------------------------------------------------------

    print(
        "\n正在广播生产运营会议公告..."
    )

    await broadcast_message(
        participants,
        announcement,
    )

    # --------------------------------------------------------
    # 第三步：ProductionAgent 发言
    # --------------------------------------------------------

    print(
        "\nProductionAgent 正在发言..."
    )

    production_result = await production_agent.reply(
        None
    )

    print_agent_result(
        "ProductionAgent 发言",
        production_result,
    )

    # 将正式文本广播给其他 Agent。
    await broadcast_message(
        [
            inventory_agent,
            procurement_agent,
        ],
        production_result,
    )

    # --------------------------------------------------------
    # 第四步：InventoryAgent 发言
    # --------------------------------------------------------

    print(
        "\nInventoryAgent 正在发言..."
    )

    inventory_result = await inventory_agent.reply(
        None
    )

    print_agent_result(
        "InventoryAgent 发言",
        inventory_result,
    )

    # 将正式文本广播给其他 Agent。
    await broadcast_message(
        [
            production_agent,
            procurement_agent,
        ],
        inventory_result,
    )

    # --------------------------------------------------------
    # 第五步：ProcurementAgent 发言
    # --------------------------------------------------------

    print(
        "\nProcurementAgent 正在发言..."
    )

    procurement_result = await procurement_agent.reply(
        None
    )

    print_agent_result(
        "ProcurementAgent 发言",
        procurement_result,
    )

    # 将正式文本广播给其他 Agent。
    await broadcast_message(
        [
            production_agent,
            inventory_agent,
        ],
        procurement_result,
    )

    # --------------------------------------------------------
    # 第六步：返回结果
    # --------------------------------------------------------

    return {
        "production": production_result,
        "inventory": inventory_result,
        "procurement": procurement_result,
    }


# ============================================================
# 案例三：顺序消息管道
# ============================================================

async def sequential_communication(
    production_agent: Agent,
    inventory_agent: Agent,
    procurement_agent: Agent,
) -> Msg:
    """
    多 Agent 顺序消息管道。

    使用 Python 显式控制执行顺序，
    不是旧版 sequential_pipeline。

    执行流程：

        UserMsg
           |
           v
        ProductionAgent
           |
           v
        消息转换
           |
           v
        InventoryAgent
           |
           v
        消息转换
           |
           v
        ProcurementAgent
           |
           v
        最终结果

    适用场景：

        上一个 Agent 的分析结果，
        是下一个 Agent 的分析输入。
    """

    # --------------------------------------------------------
    # 第一步：构造初始任务
    # --------------------------------------------------------

    request = make_user_message(
        """
请围绕制造企业生产订单 MO-20261201，
依次完成以下分析任务。

第一阶段：生产计划分析

请 ProductionAgent 分析：

1. 生产订单基本情况。
2. 计划产量。
3. 交付日期。
4. 生产计划可能存在的风险。

第二阶段：库存风险分析

请 InventoryAgent 根据前一个 Agent 的分析结果，
进一步分析：

1. 物料需求。
2. 库存可用数量。
3. 缺料风险。
4. 对生产计划的影响。

第三阶段：采购风险分析

请 ProcurementAgent 根据前两个 Agent 的分析结果，
分析：

1. 是否存在需要采购的物料。
2. 采购需求日期。
3. 需要核实的供应商交期。
4. 采购跟进建议。

注意：

当前没有提供完整的库存、供应商和采购订单数据。

不得虚构实际库存、采购订单和供应商承诺。

对于无法确认的信息，必须明确标记为待核实。
        """
    )

    # --------------------------------------------------------
    # 第二步：ProductionAgent 执行
    # --------------------------------------------------------

    print(
        "\n========== 第一阶段：生产计划分析 =========="
    )

    production_result = await production_agent.reply(
        request
    )

    print_agent_result(
        "ProductionAgent",
        production_result,
    )

    # --------------------------------------------------------
    # 第三步：转换消息并交给 InventoryAgent
    # --------------------------------------------------------

    print(
        "\n========== 第二阶段：库存风险分析 =========="
    )

    inventory_input = convert_agent_result_to_user_message(
        result=production_result,
        sender_name="ProductionAgent",
        receiver_name="InventoryAgent",
    )

    inventory_result = await inventory_agent.reply(
        inventory_input
    )

    print_agent_result(
        "InventoryAgent",
        inventory_result,
    )

    # --------------------------------------------------------
    # 第四步：转换消息并交给 ProcurementAgent
    # --------------------------------------------------------

    print(
        "\n========== 第三阶段：采购风险分析 =========="
    )

    procurement_input = convert_agent_result_to_user_message(
        result=inventory_result,
        sender_name="InventoryAgent",
        receiver_name="ProcurementAgent",
    )

    procurement_result = await procurement_agent.reply(
        procurement_input
    )

    print_agent_result(
        "ProcurementAgent",
        procurement_result,
    )

    # --------------------------------------------------------
    # 第五步：返回最终结果
    # --------------------------------------------------------

    return procurement_result


# ============================================================
# 案例四：AgentScope 原生 TeamPipeline
# ============================================================

async def team_pipeline_communication(
    coordinator_agent: Agent,
    production_agent: Agent,
    inventory_agent: Agent,
    equipment_agent: Agent,
    quality_agent: Agent,
    procurement_agent: Agent,
) -> str:
    """
    AgentScope 2.0.13 原生 TeamPipeline 演示。

    CoordinatorAgent 作为 Leader，
    负责组织多个专业 Agent 协作。

    专业 Agent：

        ProductionAgent
        InventoryAgent
        EquipmentAgent
        QualityAgent
        ProcurementAgent

    TeamPipeline 的团队协作过程：

        1. Leader 接收任务。
        2. Leader 根据任务需要分配工作。
        3. 专业 Agent 执行自己的分析任务。
        4. 专业 Agent 返回分析结果。
        5. Leader 汇总分析结果。

    注意：

        TeamPipeline 的内部消息调度由框架负责。
        不要在这里自行将原始 Agent Msg 传递给成员。
    """

    # --------------------------------------------------------
    # 第一步：定义团队成员
    # --------------------------------------------------------

    members = [

        TeamMember(
            agent=production_agent,
            description=(
                "生产计划分析专家。"
                "负责生产订单、计划产量、生产进度、"
                "交付日期和生产计划风险分析。"
            ),
        ),

        TeamMember(
            agent=inventory_agent,
            description=(
                "库存管理专家。"
                "负责物料需求、库存可用数量、"
                "物料缺口和缺料风险分析。"
            ),
        ),

        TeamMember(
            agent=equipment_agent,
            description=(
                "设备管理专家。"
                "负责设备运行状态、设备可用工时、"
                "设备故障和生产能力风险分析。"
            ),
        ),

        TeamMember(
            agent=quality_agent,
            description=(
                "质量管理专家。"
                "负责质量检验状态、不合格批次、"
                "质量异常和质量风险分析。"
            ),
        ),

        TeamMember(
            agent=procurement_agent,
            description=(
                "采购管理专家。"
                "负责物料缺口对应的采购风险、"
                "采购需求日期和供应商交期核实建议。"
            ),
        ),
    ]

    # --------------------------------------------------------
    # 第二步：创建原生 TeamPipeline
    # --------------------------------------------------------

    team = TeamPipeline(
        leader=coordinator_agent,
        members=members,
        reset_members=True,
    )

    # --------------------------------------------------------
    # 第三步：构造团队任务
    # --------------------------------------------------------

    request = make_user_message(
        """
请组织制造企业生产运营分析团队，
对生产订单 MO-20261201 进行综合风险评估。

生产订单信息：

订单编号：MO-20261201
产品名称：工业自动化控制柜
计划数量：100台
计划交付日期：2026-12-20

请根据实际需要，将专业任务分配给团队成员。

需要重点分析：

1. 生产计划和交付风险。
2. 物料库存和缺料风险。
3. 设备运行和生产能力风险。
4. 质量检验和质量异常风险。
5. 采购需求和采购交付风险。

最后请形成综合分析报告。

报告要求：

1. 明确列出已确认的业务信息。
2. 明确区分事实、分析和建议。
3. 对缺失的数据明确标记待核实。
4. 不得虚构供应商交期。
5. 不得虚构采购订单已经创建。
6. 不得虚构库存、设备或质量业务数据。
7. 不允许直接修改企业业务系统数据。
8. 明确列出需要管理人员进一步处理的风险。
        """
    )

    # --------------------------------------------------------
    # 第四步：运行 TeamPipeline
    # --------------------------------------------------------

    print(
        "\n========== AgentScope TeamPipeline 执行 =========="
    )

    print(
        "CoordinatorAgent 正在组织专业 Agent 分析..."
    )

    final_text_parts: list[str] = []

    reply_finished = False

    async for event in team.reply_stream(
        request
    ):

        # ----------------------------------------------------
        # 处理文本增量事件
        # ----------------------------------------------------

        if isinstance(
            event,
            TextBlockDeltaEvent,
        ):

            delta = event.delta

            if delta:
                final_text_parts.append(delta)

                print(
                    delta,
                    end="",
                    flush=True,
                )

        # ----------------------------------------------------
        # 处理最终回复结束事件
        # ----------------------------------------------------

        elif isinstance(
            event,
            ReplyEndEvent,
        ):

            finished_reason = getattr(
                event.finished_reason,
                "value",
                event.finished_reason,
            )

            if finished_reason == "error":

                error_detail = getattr(
                    event,
                    "error",
                    None,
                )

                raise RuntimeError(
                    f"CoordinatorAgent 执行失败：{error_detail}"
                )

            if finished_reason == "interrupted":

                raise RuntimeError(
                    "TeamPipeline 执行被中断。"
                )

            reply_finished = True

    print("\n")

    # --------------------------------------------------------
    # 第五步：检查执行结果
    # --------------------------------------------------------

    if not reply_finished:
        raise RuntimeError(
            "TeamPipeline 没有产生完整的最终回复。"
        )

    final_report = "".join(
        final_text_parts
    ).strip()

    if not final_report:
        raise RuntimeError(
            "TeamPipeline 执行结束，但没有提取到最终文本。"
        )

    print_agent_result(
        "TeamPipeline 最终报告",
        final_report,
    )

    return final_report
