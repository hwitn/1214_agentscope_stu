from app.models import (
    ProductionOrder,
    MaterialRequirement,
)


class ManufacturingBusinessService:
    """
    制造企业业务数据服务。

    正式项目中可以将这里替换为：
    - FastAPI 内部业务接口
    - MySQL 查询服务
    - ERP/MES/WMS 系统接口

    本层不依赖 AgentScope。
    """

    def get_production_order(
            self,
            order_id: str,
    ) -> ProductionOrder | None:

        orders = {
            "MO-20261201": ProductionOrder(
                order_id="MO-20261201",
                product_name="工业自动化控制柜",
                planned_quantity=100,
                delivery_date="2026-12-20",
                materials=[
                    MaterialRequirement(
                        material_code="MAT-1001",
                        material_name="工业轴承",
                        required_quantity=100,
                        required_date="2026-12-16",
                    ),
                    MaterialRequirement(
                        material_code="MAT-1002",
                        material_name="传动齿轮",
                        required_quantity=80,
                        required_date="2026-12-16",
                    ),
                ],
            )
        }

        return orders.get(order_id)

    def get_inventory(
            self,
            material_code: str,
    ) -> dict | None:

        inventory = {
            "MAT-1001": {
                "material_code": "MAT-1001",
                "material_name": "工业轴承",
                "available_quantity": 120,
                "safety_stock": 100,
                "warehouse": "一号仓库",
            },
            "MAT-1002": {
                "material_code": "MAT-1002",
                "material_name": "传动齿轮",
                "available_quantity": 35,
                "safety_stock": 80,
                "warehouse": "一号仓库",
            },
        }

        item = inventory.get(material_code)

        return dict(item) if item else None

    def get_equipment_status(self) -> list[dict]:
        return [
            {
                "equipment_code": "EQ-001",
                "equipment_name": "数控加工中心",
                "available": True,
                "available_hours": 16,
            },
            {
                "equipment_code": "EQ-002",
                "equipment_name": "自动装配线",
                "available": True,
                "available_hours": 12,
            },
        ]

    def get_quality_status(self) -> dict:
        return {
            "inspection_pending": 2,
            "unqualified_batches": 0,
            "quality_risk": "LOW",
        }

    def calculate_material_shortages(
            self,
            order: ProductionOrder,
    ) -> list[dict]:
        """
        确定性业务计算。

        缺料数量由 Python 计算，
        不让大模型自行计算关键业务数据。
        """

        results = []

        for requirement in order.materials:
            inventory = self.get_inventory(
                requirement.material_code
            )

            if inventory is None:
                results.append({
                    "material_code": requirement.material_code,
                    "material_name": requirement.material_name,
                    "required_quantity": requirement.required_quantity,
                    "available_quantity": 0,
                    "shortage_quantity": requirement.required_quantity,
                    "sufficient": False,
                    "data_missing": True,
                })
                continue

            available = inventory["available_quantity"]

            shortage = max(
                requirement.required_quantity - available,
                0,
            )

            results.append({
                "material_code": requirement.material_code,
                "material_name": requirement.material_name,
                "required_quantity": requirement.required_quantity,
                "available_quantity": available,
                "shortage_quantity": shortage,
                "sufficient": shortage == 0,
                "warehouse": inventory["warehouse"],
                "safety_stock": inventory["safety_stock"],
                "data_missing": False,
            })

        return results
