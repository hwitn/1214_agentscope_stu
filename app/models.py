
"""
app/models.py

制造企业多 Agent 系统的数据模型。

本模块统一定义：

1. 生产订单数据模型
2. 生产物料需求模型
3. Agent 任务状态
4. Agent 任务执行结果
5. 整个工作流的执行结果

设计原则：

    业务数据使用 dataclass 定义。

    任务状态使用 Enum 管理。

    Agent 执行结果使用 TaskResult 统一封装。

    整个工作流的最终结果使用 WorkflowResult 封装。

这样可以避免不同 Agent 返回的数据结构不一致。
"""

from dataclasses import (
    dataclass,
    field,
    asdict,
)

from datetime import datetime

from enum import Enum

from typing import Any


# ============================================================
# 一、任务状态枚举
# ============================================================

class TaskStatus(str, Enum):
    """
    工作流和 Agent 任务状态。

    不同状态的含义：

    PENDING：
        任务尚未开始执行。

    RUNNING：
        任务正在执行。

    RETRYING：
        任务执行失败，正在等待重新执行。

    SUCCEEDED：
        任务执行成功。

    FAILED：
        任务最终执行失败。

    SKIPPED：
        任务由于依赖条件不满足而被跳过。

    CANCELLED：
        任务被主动取消。

    PARTIAL_SUCCESS：
        整个工作流的部分任务成功，
        但存在失败或跳过的任务。

    注意：

        PARTIAL_SUCCESS 主要用于工作流最终状态。

        普通单个 Agent 任务一般使用：
        PENDING、RUNNING、RETRYING、
        SUCCEEDED、FAILED、SKIPPED、CANCELLED。
    """

    PENDING = "PENDING"

    RUNNING = "RUNNING"

    RETRYING = "RETRYING"

    SUCCEEDED = "SUCCEEDED"

    FAILED = "FAILED"

    SKIPPED = "SKIPPED"

    CANCELLED = "CANCELLED"

    # 新增：工作流部分成功
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"


# ============================================================
# 二、生产物料需求模型
# ============================================================

@dataclass
class MaterialRequirement:
    """
    生产订单中的物料需求。

    示例：

        {
            "material_code": "MAT-1001",
            "material_name": "工业轴承",
            "required_quantity": 100,
            "required_date": "2026-12-15"
        }

    字段说明：

        material_code：
            物料编码。

        material_name：
            物料名称。

        required_quantity：
            生产订单所需物料数量。

        required_date：
            物料需求日期。
    """

    material_code: str

    material_name: str

    required_quantity: int

    required_date: str


# ============================================================
# 三、生产订单模型
# ============================================================

@dataclass
class ProductionOrder:
    """
    制造企业生产订单。

    示例：

        订单编号：MO-20261201

        产品名称：工业自动化控制柜

        计划产量：100

        交付日期：2026-12-20

        物料需求：
            MAT-1001：100个
            MAT-1002：80个
    """

    # 生产订单编号
    order_id: str

    # 产品名称
    product_name: str

    # 计划生产数量
    planned_quantity: int

    # 订单交付日期
    delivery_date: str

    # 生产订单所需物料清单
    materials: list[MaterialRequirement]


# ============================================================
# 四、Agent 任务执行结果模型
# ============================================================

@dataclass
class TaskResult:
    """
    单个专业 Agent 的标准化执行结果。

    六个 Agent 均使用统一的数据结构：

        ProductionAgent
        InventoryAgent
        EquipmentAgent
        QualityAgent
        ProcurementAgent
        CoordinatorAgent

    例如：

        TaskResult(
            task_id="inventory_analysis",
            agent_name="InventoryAgent",
            status=TaskStatus.SUCCEEDED,
            summary="MAT-1002 存在物料缺口。",
            data={
                "material_code": "MAT-1002",
                "required_quantity": 80,
                "available_quantity": 35,
                "shortage_quantity": 45
            }
        )

    这样做的好处：

        1. 不同 Agent 返回统一结构。
        2. 方便 SQLite 持久化。
        3. 方便前端展示。
        4. 方便 CoordinatorAgent 汇总。
        5. 方便后续统计 Agent 成功率和执行耗时。
    """

    # --------------------------------------------------------
    # 基本任务信息
    # --------------------------------------------------------

    # 任务唯一标识
    task_id: str

    # 执行任务的 Agent 名称
    agent_name: str

    # 当前任务状态
    status: TaskStatus

    # --------------------------------------------------------
    # 任务执行结果
    # --------------------------------------------------------

    # Agent 生成的文字分析结果
    summary: str = ""

    # Agent 结构化分析结果
    #
    # 示例：
    #
    # {
    #     "risk_level": "HIGH",
    #     "material_code": "MAT-1002",
    #     "shortage_quantity": 45
    # }
    #
    # 注意：
    # 这里的结构化业务数据应经过验证。
    # 不能直接把模型生成的数据当成真实业务数据。
    data: dict[str, Any] = field(
        default_factory=dict
    )

    # 任务失败原因
    error: str | None = None

    # --------------------------------------------------------
    # 执行时间
    # --------------------------------------------------------

    # 开始时间
    started_at: str | None = None

    # 完成时间
    finished_at: str | None = None

    # 实际执行次数
    #
    # 例如：
    # 第一次成功：1
    # 第一次失败，第二次成功：2
    # 两次重试后仍失败：3
    attempts: int = 0

    # 新增：任务执行耗时，单位为秒
    duration_seconds: float | None = None

    # --------------------------------------------------------
    # 数据序列化
    # --------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """
        将 TaskResult 转换为普通字典。

        主要用于：

            1. SQLite 数据持久化。
            2. API JSON 响应。
            3. CoordinatorAgent 汇总。
            4. 日志记录。

        Enum 需要转换成字符串，
        否则直接序列化时可能产生问题。
        """

        result = asdict(self)

        # Enum 转换为字符串
        result["status"] = self.status.value

        return result


# ============================================================
# 五、整个工作流执行结果模型
# ============================================================

@dataclass
class WorkflowResult:
    """
    整个制造企业多 Agent 工作流的执行结果。

    一个工作流可能包含多个专业 Agent 任务。

    示例：

        workflow_id:
            7c7f0e9d-xxxx-xxxx

        status:
            PARTIAL_SUCCESS

        task_results:
            [
                ProductionAgent 成功,
                InventoryAgent 成功,
                EquipmentAgent 失败,
                QualityAgent 成功,
                ProcurementAgent 成功,
                CoordinatorAgent 成功
            ]

        final_report:
            综合生产运营风险评估报告。
    """

    # 工作流唯一编号
    workflow_id: str

    # 工作流最终状态
    status: TaskStatus

    # 工作流中的所有 Agent 任务结果
    task_results: list[TaskResult]

    # 综合分析报告
    final_report: str = ""

    # 工作流创建时间
    created_at: str = field(
        default_factory=lambda: datetime.now().isoformat(
            timespec="seconds"
        )
    )

    # 工作流结束时间
    finished_at: str | None = None

    # --------------------------------------------------------
    # 工作流统计属性
    # --------------------------------------------------------

    @property
    def total_tasks(self) -> int:
        """
        获取总任务数。
        """

        return len(self.task_results)

    @property
    def succeeded_tasks(self) -> int:
        """
        获取成功任务数。
        """

        return sum(
            1
            for item in self.task_results
            if item.status == TaskStatus.SUCCEEDED
        )

    @property
    def failed_tasks(self) -> int:
        """
        获取失败任务数。
        """

        return sum(
            1
            for item in self.task_results
            if item.status == TaskStatus.FAILED
        )

    @property
    def skipped_tasks(self) -> int:
        """
        获取跳过任务数。
        """

        return sum(
            1
            for item in self.task_results
            if item.status == TaskStatus.SKIPPED
        )

    # --------------------------------------------------------
    # 数据序列化
    # --------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """
        将整个工作流结果转换为字典。

        可以直接用于 FastAPI：

            return workflow_result.to_dict()

        也可以用于：

            json.dumps(
                workflow_result.to_dict(),
                ensure_ascii=False
            )
        """

        return {
            "workflow_id": self.workflow_id,

            "status": self.status.value,

            "created_at": self.created_at,

            "finished_at": self.finished_at,

            "total_tasks": self.total_tasks,

            "succeeded_tasks": self.succeeded_tasks,

            "failed_tasks": self.failed_tasks,

            "skipped_tasks": self.skipped_tasks,

            "task_results": [
                item.to_dict()
                for item in self.task_results
            ],

            "final_report": self.final_report,
        }
