import asyncio

from agentscope.pipeline import MsgHub
from agentscope.message import Msg
async def main():
    async with MsgHub():
        canyuzhe=[
            agent1,
            agent2,
            agent3
        ]
        zhuchirne=Msg(
            name="system",
            role="system",
            content="现在召开项目研讨会，请各个agent根据自己的专业职责参与讨论"
        )
    await agent1()  #先发言
    await agent2()  #
    await agent3()  # 先发言
#  消息自动广播 不等于Agent自动运行
asyncio.run(main())


# from agentscope.pipeline 
