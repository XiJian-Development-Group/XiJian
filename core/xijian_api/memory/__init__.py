"""In-process memory infrastructure (design §3.5).

记忆基础设施包。这里放的是纯进程内的设施，不属于 ``stubs``：向量索引
(:mod:`xijian_api.memory.vector_index`) 只服务于记忆召回，本身不提供任何
HTTP 路由，也不持有业务状态。

Package for in-process memory infrastructure.  It lives outside
``stubs`` because the vector index is pure machinery — it exposes no
routes and owns no business state; the memory stub drives it.
"""

__all__: list[str] = []
