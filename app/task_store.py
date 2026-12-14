"""
制造企业多 Agent 工作流任务持久化模块。

本模块使用 SQLite 保存工作流和 Agent 任务的执行记录。

主要职责：
1. 保存工作流基本信息。
2. 保存每个 Agent 任务的执行状态。
3. 保存 Agent 的结构化分析结果。
4. 保存任务失败原因和重试次数。
5. 保存任务开始时间、结束时间和执行耗时。
6. 支持根据 workflow_id 查询完整工作流执行记录。

设计原则：
- TaskStore 只负责数据持久化，不负责调用 Agent。
- Agent 任务状态由 Orchestrator 管理，TaskStore 负责记录。
- 每个数据库操作使用独立连接，避免多个异步任务共享同一个连接。
- 使用 SQLite WAL 模式，改善并发读写体验。
- 对已有数据库执行增量迁移，不要求删除旧数据库。
"""

import json
import sqlite3

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from app.models import TaskResult, TaskStatus


class TaskStore:
    """
    工作流任务持久化管理类。

    数据库包含两张核心表：

    workflows：
        保存一次完整工作流的信息。

    workflow_tasks：
        保存该工作流下各个 Agent 的执行记录。

    一个 workflow 可以包含多个 Agent task。
    """

    def __init__(
            self,
            db_path: str = "data/workflow.sqlite",
            timeout: float = 30.0,
    ):
        """
        初始化任务存储服务。

        Args:
            db_path:
                SQLite 数据库文件路径。

            timeout:
                SQLite 等待数据库锁释放的最长时间，单位为秒。
                多个 Agent 并发完成任务时，适当增加该值可以减少
                database is locked 错误。
        """

        self.db_path = Path(db_path)

        self.timeout = timeout

        # 确保数据库所在目录存在。
        self.db_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        # 初始化数据库表结构，并执行必要的字段迁移。
        self._initialize()

    # =========================================================
    # 1. 数据库连接管理
    # =========================================================

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """
        创建并管理 SQLite 数据库连接。

        注意：
        sqlite3.Connection 的 with 上下文主要负责事务提交和回滚，
        并不会自动关闭连接。

        因此这里使用 contextmanager 显式关闭连接，
        防止长期运行的服务积累大量数据库连接。
        """

        conn = sqlite3.connect(
            self.db_path,
            timeout=self.timeout,
        )

        try:
            # 将数据库记录转换为字典式访问方式。
            # 当前代码主要使用元组读取，因此保留默认行为。
            conn.execute(
                "PRAGMA busy_timeout = 30000"
            )

            # 正常退出时自动提交事务；
            # 出现异常时自动回滚事务。
            with conn:
                yield conn

        finally:
            conn.close()

    # =========================================================
    # 2. 数据库初始化
    # =========================================================

    def _initialize(self) -> None:
        """
        初始化数据库表。

        如果数据库不存在，则创建完整表结构。

        如果数据库已经存在，则通过 _migrate_schema()
        对旧表执行增量迁移。

        不会删除用户原有的工作流数据。
        """

        with self._connect() as conn:
            # WAL 模式可以改善读写并发体验。
            # 对多 Agent 并行任务写入场景比较有帮助。
            conn.execute(
                "PRAGMA journal_mode = WAL"
            )

            conn.execute(
                "PRAGMA synchronous = NORMAL"
            )

            # -------------------------------------------------
            # 工作流主表
            # -------------------------------------------------

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workflows (
                    workflow_id TEXT PRIMARY KEY,

                    status TEXT NOT NULL,

                    created_at TEXT NOT NULL,

                    finished_at TEXT,

                    final_report TEXT
                )
                """
            )

            # -------------------------------------------------
            # Agent 任务明细表
            # -------------------------------------------------

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_tasks (

                    id INTEGER PRIMARY KEY AUTOINCREMENT,

                    workflow_id TEXT NOT NULL,

                    task_id TEXT NOT NULL,

                    agent_name TEXT NOT NULL,

                    status TEXT NOT NULL,

                    result_json TEXT,

                    error TEXT,

                    attempts INTEGER NOT NULL DEFAULT 0,

                    started_at TEXT,

                    finished_at TEXT,

                    duration_seconds REAL,

                    UNIQUE(workflow_id, task_id)
                )
                """
            )

            # -------------------------------------------------
            # 增加查询索引
            # -------------------------------------------------

            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS
                idx_workflow_tasks_workflow_id
                ON workflow_tasks(workflow_id)
                """
            )

            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS
                idx_workflow_tasks_status
                ON workflow_tasks(status)
                """
            )

            # -------------------------------------------------
            # 对旧版本数据库执行增量迁移
            # -------------------------------------------------

            self._migrate_schema(conn)

    # =========================================================
    # 3. 数据库结构迁移
    # =========================================================

    @staticmethod
    def _get_columns(
            conn: sqlite3.Connection,
            table_name: str,
    ) -> set[str]:
        """
        获取指定数据表的全部字段名称。

        使用 PRAGMA table_info 查询字段信息。
        """

        rows = conn.execute(
            f"PRAGMA table_info({table_name})"
        ).fetchall()

        return {
            row[1]
            for row in rows
        }

    def _migrate_schema(
            self,
            conn: sqlite3.Connection,
    ) -> None:
        """
        对已有数据库执行增量迁移。

        当前版本新增字段：

        workflows：
            finished_at

        workflow_tasks：
            duration_seconds

        如果字段已经存在，则不会重复添加。

        这样可以兼容之前运行过的旧版本数据库。
        """

        # -------------------------------------------------
        # 工作流表迁移
        # -------------------------------------------------

        workflow_columns = self._get_columns(
            conn,
            "workflows",
        )

        if "finished_at" not in workflow_columns:
            conn.execute(
                """
                ALTER TABLE workflows
                ADD COLUMN finished_at TEXT
                """
            )

        # -------------------------------------------------
        # Agent 任务表迁移
        # -------------------------------------------------

        task_columns = self._get_columns(
            conn,
            "workflow_tasks",
        )

        if "duration_seconds" not in task_columns:
            conn.execute(
                """
                ALTER TABLE workflow_tasks
                ADD COLUMN duration_seconds REAL
                """
            )

    # =========================================================
    # 4. 状态值处理
    # =========================================================

    @staticmethod
    def _normalize_status(
            status: TaskStatus | str,
    ) -> str:
        """
        统一处理状态值。

        兼容两种传入方式：

        TaskStatus.SUCCEEDED

        "SUCCEEDED"
        """

        if isinstance(status, TaskStatus):
            return status.value

        if isinstance(status, str) and status.strip():
            return status.strip()

        raise ValueError(
            "工作流状态不能为空。"
        )

    # =========================================================
    # 5. 创建工作流
    # =========================================================

    def create_workflow(
            self,
            workflow_id: str,
    ) -> None:
        """
        创建一条工作流记录。

        工作流初始状态为 RUNNING。

        Args:
            workflow_id:
                工作流唯一标识。

        注意：
            workflow_id 使用主键约束。
            如果重复创建相同 ID，SQLite 会抛出异常。
            不会静默覆盖原有工作流。
        """

        if not workflow_id or not workflow_id.strip():
            raise ValueError(
                "workflow_id 不能为空。"
            )

        created_at = datetime.now().isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workflows (
                    workflow_id,
                    status,
                    created_at,
                    finished_at,
                    final_report
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    workflow_id,
                    TaskStatus.RUNNING.value,
                    created_at,
                    None,
                    "",
                ),
            )

    # =========================================================
    # 6. 保存 Agent 任务
    # =========================================================

    def save_task(
            self,
            workflow_id: str,
            result: TaskResult,
    ) -> None:
        """
        新增或更新一个 Agent 任务记录。

        使用：

            UNIQUE(workflow_id, task_id)

        保证同一个工作流中的同一个任务不会重复插入。

        如果任务已经存在，则更新任务状态和执行结果。

        该方法可以被 Orchestrator 多次调用，例如：

            PENDING
                ↓
            RUNNING
                ↓
            RETRYING
                ↓
            SUCCEEDED

        或者：

            PENDING
                ↓
            RUNNING
                ↓
            FAILED
        """

        if not workflow_id or not workflow_id.strip():
            raise ValueError(
                "workflow_id 不能为空。"
            )

        if not result.task_id:
            raise ValueError(
                "task_id 不能为空。"
            )

        if not result.agent_name:
            raise ValueError(
                "agent_name 不能为空。"
            )

        # -------------------------------------------------
        # 处理任务状态
        # -------------------------------------------------

        status = self._normalize_status(
            result.status
        )

        # -------------------------------------------------
        # 序列化任务结果
        # -------------------------------------------------

        # result.to_dict() 来自 models.py。
        #
        # 使用 ensure_ascii=False 保留中文。
        # default=str 用于兼容结果中可能出现的日期等对象。
        result_json = json.dumps(
            result.to_dict(),
            ensure_ascii=False,
            default=str,
        )

        # -------------------------------------------------
        # 保存任务
        # -------------------------------------------------

        with self._connect() as conn:

            # 确保工作流已经创建。
            workflow = conn.execute(
                """
                SELECT workflow_id
                FROM workflows
                WHERE workflow_id = ?
                """,
                (workflow_id,),
            ).fetchone()

            if workflow is None:
                raise ValueError(
                    f"工作流不存在，无法保存任务：{workflow_id}"
                )

            conn.execute(
                """
                INSERT INTO workflow_tasks (

                    workflow_id,

                    task_id,

                    agent_name,

                    status,

                    result_json,

                    error,

                    attempts,

                    started_at,

                    finished_at,

                    duration_seconds

                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

                ON CONFLICT(workflow_id, task_id)

                DO UPDATE SET

                    agent_name = excluded.agent_name,

                    status = excluded.status,

                    result_json = excluded.result_json,

                    error = excluded.error,

                    attempts = excluded.attempts,

                    started_at = excluded.started_at,

                    finished_at = excluded.finished_at,

                    duration_seconds = excluded.duration_seconds
                """,
                (
                    workflow_id,

                    result.task_id,

                    result.agent_name,

                    status,

                    result_json,

                    result.error,

                    result.attempts,

                    result.started_at,

                    result.finished_at,

                    getattr(
                        result,
                        "duration_seconds",
                        None,
                    ),
                ),
            )

    # =========================================================
    # 7. 结束工作流
    # =========================================================

    def finish_workflow(
            self,
            workflow_id: str,
            status: TaskStatus | str,
            final_report: str,
    ) -> None:
        """
        更新工作流最终状态。

        常见状态：

            SUCCEEDED
                所有必要任务成功，最终报告正常生成。

            PARTIAL_SUCCESS
                部分专业 Agent 任务失败或跳过，
                但 Coordinator 成功生成了部分分析报告。

            FAILED
                工作流执行失败，或者 Coordinator 无法生成最终报告。

        Args:
            workflow_id:
                工作流唯一标识。

            status:
                工作流最终状态。

            final_report:
                CoordinatorAgent 输出的最终报告。
        """

        if not workflow_id or not workflow_id.strip():
            raise ValueError(
                "workflow_id 不能为空。"
            )

        normalized_status = self._normalize_status(
            status
        )

        finished_at = datetime.now().isoformat()

        with self._connect() as conn:

            cursor = conn.execute(
                """
                UPDATE workflows

                SET
                    status = ?,

                    final_report = ?,

                    finished_at = ?

                WHERE workflow_id = ?
                """,
                (
                    normalized_status,

                    final_report,

                    finished_at,

                    workflow_id,
                ),
            )

            # 如果更新记录数量为 0，说明工作流不存在。
            if cursor.rowcount == 0:
                raise ValueError(
                    f"工作流不存在，无法更新状态：{workflow_id}"
                )

    # =========================================================
    # 8. 查询工作流
    # =========================================================

    def get_workflow(
            self,
            workflow_id: str,
    ) -> dict[str, Any] | None:
        """
        根据 workflow_id 查询完整工作流记录。

        返回结构：

        {
            "workflow_id": "...",
            "status": "SUCCEEDED",
            "created_at": "...",
            "finished_at": "...",
            "final_report": "...",
            "tasks": [
                {
                    "task_id": "...",
                    "agent_name": "...",
                    "status": "SUCCEEDED",
                    "result": {...},
                    "error": None,
                    "attempts": 1,
                    "started_at": "...",
                    "finished_at": "...",
                    "duration_seconds": 2.5
                }
            ]
        }

        如果工作流不存在，返回 None。
        """

        with self._connect() as conn:

            # -------------------------------------------------
            # 查询工作流基本信息
            # -------------------------------------------------

            workflow = conn.execute(
                """
                SELECT

                    workflow_id,

                    status,

                    created_at,

                    finished_at,

                    final_report

                FROM workflows

                WHERE workflow_id = ?
                """,
                (workflow_id,),
            ).fetchone()

            if workflow is None:
                return None

            # -------------------------------------------------
            # 查询该工作流下的所有 Agent 任务
            # -------------------------------------------------

            tasks = conn.execute(
                """
                SELECT

                    task_id,

                    agent_name,

                    status,

                    result_json,

                    error,

                    attempts,

                    started_at,

                    finished_at,

                    duration_seconds

                FROM workflow_tasks

                WHERE workflow_id = ?

                ORDER BY id
                """,
                (workflow_id,),
            ).fetchall()

        # -----------------------------------------------------
        # 组装任务结果
        # -----------------------------------------------------

        task_list = []

        for item in tasks:

            result_data = None

            if item[3]:

                try:
                    result_data = json.loads(
                        item[3]
                    )

                except json.JSONDecodeError as exc:

                    # 不静默忽略损坏的 JSON。
                    raise ValueError(
                        f"任务结果 JSON 损坏："
                        f"workflow_id={workflow_id}, "
                        f"task_id={item[0]}"
                    ) from exc

            task_list.append(
                {
                    "task_id": item[0],

                    "agent_name": item[1],

                    "status": item[2],

                    "result": result_data,

                    "error": item[4],

                    "attempts": item[5],

                    "started_at": item[6],

                    "finished_at": item[7],

                    "duration_seconds": item[8],
                }
            )

        # -----------------------------------------------------
        # 返回完整工作流数据
        # -----------------------------------------------------

        return {
            "workflow_id": workflow[0],

            "status": workflow[1],

            "created_at": workflow[2],

            "finished_at": workflow[3],

            "final_report": workflow[4],

            "tasks": task_list,
        }

    # =========================================================
    # 9. 查询工作流任务列表
    # =========================================================

    def get_workflow_tasks(
            self,
            workflow_id: str,
    ) -> list[dict[str, Any]]:
        """
        单独查询一个工作流中的全部 Agent 任务。

        适合用于：
        - 前端任务执行面板。
        - Agent 状态监控。
        - 工作流执行日志展示。
        """

        workflow = self.get_workflow(
            workflow_id
        )

        if workflow is None:
            return []

        return workflow["tasks"]

    # =========================================================
    # 10. 查询工作流是否存在
    # =========================================================

    def workflow_exists(
            self,
            workflow_id: str,
    ) -> bool:
        """
        检查工作流是否存在。
        """

        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1
                FROM workflows
                WHERE workflow_id = ?
                LIMIT 1
                """,
                (workflow_id,),
            ).fetchone()

        return row is not None
