"""
app/orchestrator.py

制造企业生产运营多 Agent 工作流编排器。

适配版本：
    agentscope==2.0.13

核心职责：
    1. 读取制造企业生产订单。
    2. 调用业务服务计算确定性的业务数据。
    3. 调用 ProductionAgent 分析生产计划。
    4. 并发调用 InventoryAgent、EquipmentAgent、QualityAgent。
    5. 调用 ProcurementAgent 分析采购风险。
    6. 调用 CoordinatorAgent 生成综合报告。
    7. 实现 Agent 独立超时、重试和失败记录。
    8. 将工作流及任务状态持久化到 SQLite。

架构职责：

AgentScope：
    负责 Agent 推理、消息处理和模型调用。

ManufacturingOrchestrator：
    负责工作流编排、并发执行、超时、重试和状态管理。

ManufacturingBusinessService：
    负责真实业务数据读取和确定性业务规则计算。

TaskStore：
    负责工作流和任务执行记录持久化。

重要原则：

    LLM 负责分析，不负责伪造业务数据。
    物料缺口由 Python 业务逻辑计算。
    Agent 只生成分析建议，不直接修改业务数据。
"""

import asyncio
import json
import uuid

from datetime import datetime
from typing import Any

# AgentScope 2.0.13：
# 普通文本用户输入使用 UserMsg。
#
# 不再使用 Msg(content="普通字符串") 的旧式构造方式。
from agentscope.message import UserMsg

from app.models import (
    TaskResult,
    TaskStatus,
    WorkflowResult,
)

from app.business_service import ManufacturingBusinessService
from app.task_store import TaskStore
from app.config import settings


# ============================================================
# 一、Agent 调用异常
# ============================================================

class AgentCallError(RuntimeError):
    """
    Agent 多次调用失败时产生的异常。

    除了保存最终错误信息，
    还保存真实的执行次数。

    这样可以避免失败任务一律记录最大重试次数。
    """

    def __init__(
            self,
            message: str,
            attempts: int,
    ):
        super().__init__(message)
        self.attempts = attempts


# ============================================================
# 二、通用消息处理函数
# ============================================================

def message_text(msg: Any) -> str:
    """
    安全提取 AgentScope 消息中的正式文本。

    Agent 可能返回包含不同内容块的消息，
    例如文本块、工具调用块、ThinkingBlock 等。

    本方法只提取 get_text_content() 返回的文本，
    不直接将整个消息对象转换成字符串。

    参数：
        msg:
            AgentScope 返回的消息对象。

    返回：
        str:
            提取后的普通文本。
    """

    if msg is None:
        return ""

    if isinstance(msg, str):
        return msg.strip()

    getter = getattr(
        msg,
        "get_text_content",
        None,
    )

    if callable(getter):

        content = getter()

        if isinstance(content, str):
            return content.strip()

        return ""

    # 不使用 str(msg) 作为兜底。
    #
    # 因为某些消息对象的字符串表示可能包含
    # 内部内容块、工具调用或其他非业务文本。
    return ""


def make_message(
        content: str,
        name: str = "user",
) -> UserMsg:
    """
    创建 AgentScope 2.0.13 用户消息。

    统一使用 UserMsg，避免 Msg.content 类型不兼容。

    参数：
        content:
            消息正文。

        name:
            消息发送者名称。

    返回：
        UserMsg:
            AgentScope 用户消息对象。
    """

    if not isinstance(content, str):
        raise TypeError(
            "消息 content 必须是字符串。"
        )

    content = content.strip()

    if not content:
        raise ValueError(
            "消息 content 不能为空。"
        )

    return UserMsg(
        name=name,
        content=content,
    )


def to_json_text(data: Any) -> str:
    """
    将业务数据转换为 JSON 文本。

    default=str：
        兼容日期、Decimal、枚举等对象。

    注意：
        这里只负责数据展示，
        不修改业务数据。
    """

    return json.dumps(
        data,
        ensure_ascii=False,
        indent=2,
        default=str,
    )


def current_time() -> str:
    """
    获取当前时间。

    使用 ISO 格式保存。
    """

    return datetime.now().isoformat(
        timespec="seconds"
    )


# ============================================================
# 三、制造企业多 Agent 工作流编排器
# ============================================================

class ManufacturingOrchestrator:
    """
    制造企业生产运营多 Agent 编排器。

    六个 Agent：

        1. ProductionAgent
        2. InventoryAgent
        3. EquipmentAgent
        4. QualityAgent
        5. ProcurementAgent
        6. CoordinatorAgent

    工作流阶段：

        第一阶段：读取生产订单和业务数据

        第二阶段：生产计划分析

        第三阶段：库存、设备、质量并行分析

        第四阶段：采购风险分析

        第五阶段：综合报告生成

        第六阶段：工作流状态持久化
    """

    def __init__(
            self,
            agents: dict,
            business_service: ManufacturingBusinessService,
            task_store: TaskStore,
    ):
        """
        初始化工作流编排器。

        参数：

            agents：
                六个 Agent 组成的字典。

            business_service：
                制造企业业务服务。

            task_store：
                SQLite 任务存储服务。
        """

        self.agents = agents

        self.business_service = business_service

        self.task_store = task_store

        # 单个 Agent 最大执行时间。
        self.timeout = settings.AGENT_TIMEOUT_SECONDS

        # 最大重试次数。
        #
        # max_retries=2：
        # 最多执行 3 次。
        self.max_retries = settings.AGENT_MAX_RETRIES

        # 检查六个 Agent 是否全部注入。
        self._validate_agents()

    # ========================================================
    # 3.1 Agent 完整性检查
    # ========================================================

    def _validate_agents(self) -> None:
        """
        检查工作流需要的六个 Agent 是否全部存在。
        """

        required_agents = {
            "ProductionAgent",
            "InventoryAgent",
            "EquipmentAgent",
            "QualityAgent",
            "ProcurementAgent",
            "CoordinatorAgent",
        }

        missing_agents = (
                required_agents - set(self.agents.keys())
        )

        if missing_agents:
            raise ValueError(
                "缺少必要的 Agent："
                + ", ".join(sorted(missing_agents))
            )

        # 检查超时配置。
        if self.timeout <= 0:
            raise ValueError(
                "AGENT_TIMEOUT_SECONDS 必须大于 0。"
            )

        # 检查重试配置。
        if self.max_retries < 0:
            raise ValueError(
                "AGENT_MAX_RETRIES 不能小于 0。"
            )

    # ========================================================
    # 四、Agent 调用、超时和重试
    # ========================================================

    async def _call_agent(
            self,
            agent,
            msg: UserMsg,
    ) -> tuple[Any, int]:
        """
        调用 Agent，并实现超时和重试。

        使用当前项目采用的 AgentScope 2.x 调用方式：

            response = await agent.reply(msg)

        参数：

            agent：
                AgentScope Agent 实例。

            msg：
                UserMsg 输入消息。

        返回：

            response：
                Agent 返回的消息对象。

            attempts：
                实际执行次数。

        注意：

            本方法不负责业务任务持久化。
            持久化由 _run_single_task 负责。
        """

        last_error = None

        actual_attempts = 0

        # 最大执行次数 = 最大重试次数 + 1。
        for attempt in range(self.max_retries + 1):

            actual_attempts = attempt + 1

            try:

                print(
                    f"\n[Agent调用] "
                    f"{agent.name} "
                    f"第 {actual_attempts} 次执行"
                )

                # 为单个 Agent 设置独立超时。
                response = await asyncio.wait_for(
                    agent.reply(msg),
                    timeout=self.timeout,
                )

                if response is None:
                    raise RuntimeError(
                        "Agent 返回结果为空。"
                    )

                # 如果 Agent 返回消息没有正式文本，
                # 不能将空内容当成成功的业务分析结果。
                response_content = message_text(response)

                if not response_content:
                    raise RuntimeError(
                        "Agent 返回消息中没有可提取的文本内容。"
                    )

                return response, actual_attempts

            except asyncio.CancelledError:

                # 协程取消属于控制流信号，
                # 不能当成普通模型调用失败进行重试。
                raise

            except Exception as exc:

                last_error = exc

                print(
                    f"[Agent调用失败] "
                    f"{agent.name} "
                    f"第 {actual_attempts} 次：{exc}"
                )

                # 达到最大执行次数。
                if attempt >= self.max_retries:
                    break

                # 指数退避。
                wait_seconds = 2 ** attempt

                print(
                    f"[Agent重试] "
                    f"{wait_seconds} 秒后重新执行"
                )

                await asyncio.sleep(
                    wait_seconds
                )

        raise AgentCallError(
            message=(
                f"Agent 调用最终失败：{last_error}"
            ),
            attempts=actual_attempts,
        )

    # ========================================================
    # 五、任务记录持久化
    # ========================================================

    def _save_task(
            self,
            workflow_id: str,
            result: TaskResult,
    ) -> None:
        """
        保存任务执行记录。

        所有 SQLite 操作都交给 TaskStore。
        """

        self.task_store.save_task(
            workflow_id,
            result,
        )

    # ========================================================
    # 六、执行单个 Agent 任务
    # ========================================================

    async def _run_single_task(
            self,
            workflow_id: str,
            task_id: str,
            agent_name: str,
            message: UserMsg,
    ) -> tuple[TaskResult, Any | None]:
        """
        执行一个 Agent 任务。

        任务执行过程：

            1. 创建 RUNNING 记录。
            2. 调用 Agent。
            3. 实现超时和重试。
            4. 更新 SUCCEEDED 或 FAILED。
            5. 保存任务结果。

        普通 Agent 调用失败不会直接中断其他任务。
        """

        started_at = current_time()

        # ----------------------------------------------------
        # 第一步：创建任务运行记录
        # ----------------------------------------------------

        result = TaskResult(
            task_id=task_id,
            agent_name=agent_name,
            status=TaskStatus.RUNNING,
            started_at=started_at,
        )

        self._save_task(
            workflow_id,
            result,
        )

        actual_attempts = 0

        try:

            # ------------------------------------------------
            # 第二步：调用 Agent
            # ------------------------------------------------

            response, actual_attempts = await self._call_agent(
                self.agents[agent_name],
                message,
            )

            # ------------------------------------------------
            # 第三步：更新成功状态
            # ------------------------------------------------

            result.status = TaskStatus.SUCCEEDED

            result.summary = message_text(response)

            result.attempts = actual_attempts

            result.finished_at = current_time()

            result.error = None

            self._save_task(
                workflow_id,
                result,
            )

            print(
                f"[任务成功] "
                f"{task_id} / {agent_name}"
            )

            return result, response

        except asyncio.CancelledError:

            # 任务取消时，先记录当前任务状态，
            # 再将取消信号继续向上抛出。
            result.status = TaskStatus.FAILED

            result.error = "任务执行被取消。"

            result.attempts = actual_attempts

            result.finished_at = current_time()

            self._save_task(
                workflow_id,
                result,
            )

            raise

        except Exception as exc:

            # ------------------------------------------------
            # 第四步：更新失败状态
            # ------------------------------------------------

            result.status = TaskStatus.FAILED

            result.error = str(exc)

            # AgentCallError 保存真实尝试次数。
            if isinstance(exc, AgentCallError):

                result.attempts = exc.attempts

            else:

                result.attempts = actual_attempts

            result.finished_at = current_time()

            self._save_task(
                workflow_id,
                result,
            )

            print(
                f"[任务失败] "
                f"{task_id} / {agent_name}：{exc}"
            )

            # 返回 None，允许其他独立任务继续执行。
            return result, None

    # ========================================================
    # 七、并行执行多个专业 Agent
    # ========================================================

    async def _run_fanout_stage(
            self,
            workflow_id: str,
            task_definitions: list[tuple[str, str]],
            message: UserMsg,
    ) -> list[TaskResult]:
        """
        并行执行多个专业 Agent。

        示例：

            [
                ("inventory_analysis", "InventoryAgent"),
                ("equipment_analysis", "EquipmentAgent"),
                ("quality_analysis", "QualityAgent"),
            ]

        每个 Agent 拥有独立的：

            1. UserMsg 消息对象。
            2. 执行协程。
            3. 超时控制。
            4. 重试机制。
            5. SQLite 任务记录。

        使用 asyncio.gather() 实现并行执行。

        这里不使用旧版 fanout_pipeline。
        """

        if not task_definitions:
            return []

        # ----------------------------------------------------
        # 第一步：提取原始消息文本
        # ----------------------------------------------------

        context_text = message_text(message)

        if not context_text:
            raise ValueError(
                "并行阶段的输入消息不能为空。"
            )

        # 检查 Agent 名称，防止配置错误。
        for task_id, agent_name in task_definitions:

            if agent_name not in self.agents:
                raise ValueError(
                    f"并行任务 {task_id} 对应的 Agent 不存在："
                    f"{agent_name}"
                )

        # ----------------------------------------------------
        # 第二步：为每个 Agent 创建独立协程
        # ----------------------------------------------------

        coroutines = []

        for task_id, agent_name in task_definitions:
            # 关键修复：
            #
            # 不再让多个 Agent 共享同一个 UserMsg。
            #
            # 每个 Agent 都创建自己的消息对象。
            agent_message = make_message(
                content=context_text,
                name="user",
            )

            coroutine = self._run_single_task(
                workflow_id=workflow_id,
                task_id=task_id,
                agent_name=agent_name,
                message=agent_message,
            )

            coroutines.append(coroutine)

        # ----------------------------------------------------
        # 第三步：并发执行
        # ----------------------------------------------------

        execution_results = await asyncio.gather(
            *coroutines,
            return_exceptions=True,
        )

        # ----------------------------------------------------
        # 第四步：收集执行结果
        # ----------------------------------------------------

        task_results = []

        for index, execution_result in enumerate(
                execution_results
        ):

            task_id, agent_name = task_definitions[index]

            if isinstance(
                    execution_result,
                    asyncio.CancelledError,
            ):
                # 不吞掉任务取消信号。
                raise execution_result

            if isinstance(
                    execution_result,
                    BaseException,
            ):

                # 处理 _run_single_task 外部发生的异常。
                task_result = TaskResult(
                    task_id=task_id,
                    agent_name=agent_name,
                    status=TaskStatus.FAILED,
                    error=str(execution_result),
                    attempts=0,
                    finished_at=current_time(),
                )

                self._save_task(
                    workflow_id,
                    task_result,
                )

                task_results.append(
                    task_result
                )

            else:

                # 正常返回：
                #
                # (TaskResult, AgentResponse)
                task_result, _ = execution_result

                task_results.append(
                    task_result
                )

        return task_results

    # ========================================================
    # 八、工作流主入口
    # ========================================================

    async def run(
            self,
            order_id: str,
    ) -> WorkflowResult:
        """
        执行制造企业生产运营分析工作流。

        参数：

            order_id：
                生产订单编号。

        返回：

            WorkflowResult：
                完整工作流执行结果。
        """

        # ----------------------------------------------------
        # 第一步：创建工作流 ID
        # ----------------------------------------------------

        workflow_id = str(uuid.uuid4())

        task_results: list[TaskResult] = []

        final_report = ""

        workflow_created = False

        try:

            # =================================================
            # 第二步：创建工作流记录
            # =================================================

            self.task_store.create_workflow(
                workflow_id,
            )

            workflow_created = True

            # =================================================
            # 第一阶段：读取生产订单和业务数据
            # =================================================

            print(
                "\n========== 第一阶段：业务数据读取 =========="
            )

            # ------------------------------------------------
            # 1.1 查询生产订单
            # ------------------------------------------------

            order = (
                self.business_service.get_production_order(
                    order_id
                )
            )

            if order is None:
                raise ValueError(
                    f"生产订单不存在：{order_id}"
                )

            # ------------------------------------------------
            # 1.2 计算物料缺口
            # ------------------------------------------------

            # 重要：
            # 物料缺口必须由 Python 业务逻辑计算。
            # 不允许大模型自行估算库存缺口。

            shortages = (
                self.business_service.calculate_material_shortages(
                    order
                )
            )

            # ------------------------------------------------
            # 1.3 查询设备状态
            # ------------------------------------------------

            equipment_data = (
                self.business_service.get_equipment_status()
            )

            # ------------------------------------------------
            # 1.4 查询质量状态
            # ------------------------------------------------

            quality_data = (
                self.business_service.get_quality_status()
            )

            # ------------------------------------------------
            # 1.5 整理生产订单数据
            # ------------------------------------------------

            order_data = {
                "order_id": order.order_id,
                "product_name": order.product_name,
                "planned_quantity": order.planned_quantity,
                "delivery_date": order.delivery_date,
                "materials": [
                    {
                        "material_code": item.material_code,
                        "material_name": item.material_name,
                        "required_quantity": item.required_quantity,
                        "required_date": item.required_date,
                    }
                    for item in order.materials
                ],
            }

            print(
                "[业务数据] 生产订单读取成功：",
                order_id,
            )

            print(
                "[业务数据] 物料缺口计算完成：",
                to_json_text(shortages),
            )

            # =================================================
            # 第二阶段：生产计划分析
            # =================================================

            print(
                "\n========== 第二阶段：生产计划分析 =========="
            )

            production_message = make_message(
                content=(
                    "请分析以下生产订单的生产计划风险。\n\n"

                    "请重点关注：\n"

                    "1. 订单基本情况。\n"
                    "2. 计划产量。\n"
                    "3. 交付日期。\n"
                    "4. 生产计划风险。\n"
                    "5. 需要进一步核实的信息。\n\n"

                    "生产订单数据：\n"
                    f"{to_json_text(order_data)}"
                )
            )

            production_result, production_response = (
                await self._run_single_task(
                    workflow_id=workflow_id,
                    task_id="production_analysis",
                    agent_name="ProductionAgent",
                    message=production_message,
                )
            )

            task_results.append(
                production_result
            )

            # 生产 Agent 失败不代表其他业务数据失效。
            if production_result.status == TaskStatus.SUCCEEDED:

                production_summary = (
                    production_result.summary
                )

            else:

                production_summary = (
                    "生产计划分析未成功。\n"
                    f"失败原因：{production_result.error}"
                )

            # =================================================
            # 第三阶段：库存、设备、质量并行分析
            # =================================================

            print(
                "\n========== 第三阶段：专业 Agent 并行分析 =========="
            )

            # ------------------------------------------------
            # 3.1 准备并行分析上下文
            # ------------------------------------------------

            parallel_context = {

                "production_order": order_data,

                # 物料缺口来自 Python 业务服务。
                "inventory_shortages": shortages,

                "equipment_status": equipment_data,

                "quality_status": quality_data,

                "production_analysis": production_summary,

                "data_notes": [
                    "所有业务数据均来自业务服务。",
                    "物料缺口是程序计算结果，不是模型估算。",
                    "如果数据缺失，必须明确指出。",
                    "不得虚构库存、设备和质量数据。",
                ],
            }

            fanout_message = make_message(
                content=(
                    "请根据以下业务数据，"
                    "从各自专业角度分析生产订单风险。\n\n"

                    "请严格遵守各自 Agent 的职责范围。\n\n"

                    "业务上下文：\n"
                    f"{to_json_text(parallel_context)}"
                )
            )

            # ------------------------------------------------
            # 3.2 并行执行三个专业 Agent
            # ------------------------------------------------

            fanout_results = await self._run_fanout_stage(

                workflow_id=workflow_id,

                task_definitions=[
                    (
                        "inventory_analysis",
                        "InventoryAgent",
                    ),
                    (
                        "equipment_analysis",
                        "EquipmentAgent",
                    ),
                    (
                        "quality_analysis",
                        "QualityAgent",
                    ),
                ],

                message=fanout_message,
            )

            task_results.extend(
                fanout_results
            )

            # ------------------------------------------------
            # 3.3 整理三个 Agent 的执行结果
            # ------------------------------------------------

            result_map = {
                item.task_id: item
                for item in fanout_results
            }

            inventory_result = result_map[
                "inventory_analysis"
            ]

            equipment_result = result_map[
                "equipment_analysis"
            ]

            quality_result = result_map[
                "quality_analysis"
            ]

            # =================================================
            # 第四阶段：采购风险分析
            # =================================================

            print(
                "\n========== 第四阶段：采购风险分析 =========="
            )

            # ------------------------------------------------
            # 4.1 整理采购分析上下文
            # ------------------------------------------------

            if inventory_result.status == TaskStatus.SUCCEEDED:

                inventory_analysis = (
                    inventory_result.summary
                )

                inventory_analysis_status = "SUCCEEDED"

            else:

                inventory_analysis = (
                    "库存 Agent 分析未成功。\n"
                    f"失败原因：{inventory_result.error}"
                )

                inventory_analysis_status = "FAILED"

            procurement_context = {

                "production_order": order_data,

                # 采购判断依据之一：
                # Python 计算的确定性物料缺口。
                "material_shortages": shortages,

                "inventory_analysis_status": (
                    inventory_analysis_status
                ),

                "inventory_analysis": inventory_analysis,

                "procurement_requirements": [
                    "根据物料缺口分析采购风险。",
                    "分析物料需求日期。",
                    "明确需要采购人员核实的供应商交期。",
                    "给出采购跟进建议。",
                    "不得虚构采购订单和供应商承诺。",
                    "采购建议不代表采购审批已经通过。",
                ],
            }

            procurement_message = make_message(
                content=(
                    "请根据以下生产订单和物料供应数据，"
                    "分析采购风险并提出采购跟进建议。\n\n"
                    f"{to_json_text(procurement_context)}"
                )
            )

            # ------------------------------------------------
            # 4.2 调用 ProcurementAgent
            # ------------------------------------------------

            procurement_result, procurement_response = (
                await self._run_single_task(
                    workflow_id=workflow_id,
                    task_id="procurement_analysis",
                    agent_name="ProcurementAgent",
                    message=procurement_message,
                )
            )

            task_results.append(
                procurement_result
            )

            # =================================================
            # 第五阶段：综合报告生成
            # =================================================

            print(
                "\n========== 第五阶段：综合报告生成 =========="
            )

            # ------------------------------------------------
            # 5.1 整理专业 Agent 执行记录
            # ------------------------------------------------

            failed_tasks = [
                item
                for item in task_results
                if item.status in {
                    TaskStatus.FAILED,
                    TaskStatus.SKIPPED,
                }
            ]

            successful_tasks = [
                item
                for item in task_results
                if item.status == TaskStatus.SUCCEEDED
            ]

            report_context = {

                "workflow_id": workflow_id,

                "production_order": order_data,

                "inventory_shortages": shortages,

                "equipment_data": equipment_data,

                "quality_data": quality_data,

                "task_results": [
                    item.to_dict()
                    for item in task_results
                ],

                "successful_task_ids": [
                    item.task_id
                    for item in successful_tasks
                ],

                "failed_task_ids": [
                    item.task_id
                    for item in failed_tasks
                ],

                "report_requirements": [
                    "生产订单基本情况。",
                    "生产计划风险。",
                    "物料供应风险。",
                    "设备保障风险。",
                    "质量风险。",
                    "采购建议。",
                    "综合风险等级。",
                    "尚未完成或需要人工核实的事项。",
                ],
            }

            # ------------------------------------------------
            # 5.2 构造综合报告消息
            # ------------------------------------------------

            report_message = make_message(
                content=(
                    "请根据以下完整执行记录，"
                    "生成制造企业生产运营风险评估报告。\n\n"

                    "必须遵守以下要求：\n"

                    "1. 不得编造任何业务数据。\n"

                    "2. 不得把建议说成已经执行的操作。\n"

                    "3. 如果存在失败或跳过的任务，"
                    "必须明确说明报告不完整。\n"

                    "4. 不得隐瞒任何任务执行失败。\n"

                    "5. 对于缺失数据，必须标注待核实。\n"

                    "6. 综合风险等级必须结合现有证据判断，"
                    "不能在证据不足时给出确定结论。\n\n"

                    "报告上下文：\n"
                    f"{to_json_text(report_context)}"
                )
            )

            # ------------------------------------------------
            # 5.3 调用 CoordinatorAgent
            # ------------------------------------------------

            coordinator_result, coordinator_response = (
                await self._run_single_task(
                    workflow_id=workflow_id,
                    task_id="final_report",
                    agent_name="CoordinatorAgent",
                    message=report_message,
                )
            )

            task_results.append(
                coordinator_result
            )

            # ------------------------------------------------
            # 5.4 获取最终报告
            # ------------------------------------------------

            if coordinator_result.status == TaskStatus.SUCCEEDED:

                final_report = (
                    coordinator_result.summary
                )

            else:

                final_report = (
                    "综合风险报告生成失败。\n"
                    f"失败原因：{coordinator_result.error}"
                )

            # =================================================
            # 第六阶段：确定工作流最终状态
            # =================================================

            print(
                "\n========== 第六阶段：确定工作流状态 =========="
            )

            # ------------------------------------------------
            # 6.1 检查是否存在失败任务
            # ------------------------------------------------

            has_failed_tasks = any(
                item.status in {
                    TaskStatus.FAILED,
                    TaskStatus.SKIPPED,
                }
                for item in task_results
            )

            # ------------------------------------------------
            # 6.2 判断工作流状态
            # ------------------------------------------------

            if coordinator_result.status != TaskStatus.SUCCEEDED:

                workflow_status = TaskStatus.FAILED

            elif has_failed_tasks:

                workflow_status = TaskStatus.PARTIAL_SUCCESS

            else:

                workflow_status = TaskStatus.SUCCEEDED

            # ------------------------------------------------
            # 6.3 持久化最终状态
            # ------------------------------------------------

            self.task_store.finish_workflow(
                workflow_id=workflow_id,
                status=workflow_status.value,
                final_report=final_report,
            )

            print(
                f"\n[工作流完成] workflow_id={workflow_id}"
            )

            print(
                f"[工作流状态] {workflow_status.value}"
            )

            # ------------------------------------------------
            # 6.4 返回工作流结果
            # ------------------------------------------------

            return WorkflowResult(
                workflow_id=workflow_id,
                status=workflow_status,
                task_results=task_results,
                final_report=final_report,
            )

        except asyncio.CancelledError:

            # 用户主动取消任务或上层协程取消时，
            # 不把取消信号伪装成普通业务异常。
            #
            # 如果工作流已经创建，尽可能保存终止状态。

            if workflow_created:

                try:

                    self.task_store.finish_workflow(
                        workflow_id=workflow_id,
                        status=TaskStatus.FAILED.value,
                        final_report="工作流执行被取消。",
                    )

                except Exception as store_exc:

                    print(
                        "[工作流取消状态保存失败]",
                        store_exc,
                    )

            raise

        except Exception as exc:

            # =================================================
            # 工作流级异常处理
            # =================================================

            error_report = (
                f"工作流执行失败：{exc}"
            )

            print(
                "\n[工作流异常]",
                error_report,
            )

            # 如果工作流已经创建，
            # 尝试保存 FAILED 状态。
            if workflow_created:

                try:

                    self.task_store.finish_workflow(
                        workflow_id=workflow_id,
                        status=TaskStatus.FAILED.value,
                        final_report=error_report,
                    )

                except Exception as store_exc:

                    print(
                        "[工作流状态保存失败]",
                        store_exc,
                    )

            return WorkflowResult(
                workflow_id=workflow_id,
                status=TaskStatus.FAILED,
                task_results=task_results,
                final_report=error_report,
            )
