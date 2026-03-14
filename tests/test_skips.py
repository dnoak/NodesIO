import asyncio
import random
import uuid
from nodesIO.engine.node import Node
from nodesIO.models.node import NodeExecutorConfig, NodeIO, NodeIOStatus, NodeIOSource, NotProcessed
from dataclasses import dataclass, field
from typing import Any, Literal
from rich import print

@dataclass
class Concatenator(Node):
    config: NodeExecutorConfig = field(
        default_factory=lambda: NodeExecutorConfig(error_default_policy='stop')
    )
    
    async def execute(self, ctx) -> list[str]:
        await asyncio.sleep(random.random()*0.1) # to test random execution order

        nodes_to_skip = []
        for node in SKIP_NODES:
            if node in [n.name for n in self._output_nodes]:
                nodes_to_skip.append(node)
        if nodes_to_skip:
            ctx.routing.skip(nodes_to_skip)
        
        return sum(ctx.inputs.outputs, []) + [self.name] # flatten

A = Concatenator(name='A')
B = Concatenator(name='B')
C = Concatenator(name='C')
D = Concatenator(name='D')

A.connect(B)
A.connect(C)
B.connect(D)
C.connect(D)

SKIP_NODES: list[str] = []
SESSION_ID = 'session_1'

def nodeio_gen(execution_id: str):
    return NodeIO(
        source=NodeIOSource(session_id=SESSION_ID, execution_id=execution_id, node=None),
        status=NodeIOStatus(),
        output=[],
    )

async def create_session(nodeio: NodeIO):
    global FAIL_ON_NODES
    FAIL_ON_NODES = []
    await A.run(nodeio)

async def test_skip(
        skip_nodes: list[str], 
        assert_output: dict[str, Any],
        assert_status: dict[str, str],
    ):
    global SKIP_NODES
    SKIP_NODES = skip_nodes

    execution_id = uuid.uuid4().hex
    res = (await A.run(nodeio_gen(execution_id)))[0]
    executions = Node.workflow.sessions[SESSION_ID].executions[execution_id]
    
    for nodeio in executions.nodes.values():
        if nodeio.source.node is None:
            continue
        assert nodeio.status.execution == assert_status[nodeio.source.node.name], f'{skip_nodes=}, {nodeio.source.node.name}: {nodeio.status.execution}'
        assert nodeio.output == assert_output[nodeio.source.node.name], f'{skip_nodes=}, {nodeio.source.node.name}: {nodeio.output}'


async def skip_test():
    await create_session(nodeio_gen('exec_1'))

    await test_skip(
        skip_nodes=[], 
        assert_output={'A': ['A'], 'B': ['A', 'B'], 'C': ['A', 'C'], 'D': ['A', 'B', 'A', 'C', 'D']},
        assert_status={'A': 'success', 'B': 'success', 'C': 'success', 'D': 'success'},
    )
    # A doesn't make sense to skip, because it's the start node and can't be skipped within itself
    await test_skip(
        skip_nodes=['B'],
        assert_output={'A': ['A'], 'B': NotProcessed(), 'C': ['A', 'C'], 'D': ['A', 'C', 'D']},
        assert_status={'A': 'success', 'B': 'skipped', 'C': 'success', 'D': 'success'},
    )
    await test_skip(
        skip_nodes=['C'],
        assert_output={'A': ['A'], 'B': ['A', 'B'], 'C': NotProcessed(), 'D': ['A', 'B', 'D']},
        assert_status={'A': 'success', 'B': 'success', 'C': 'skipped', 'D': 'success'},
    )
    await test_skip(
        skip_nodes=['D'],
        assert_output={'A': ['A'], 'B': ['A', 'B'], 'C': ['A', 'C'], 'D': NotProcessed()},
        assert_status={'A': 'success', 'B': 'success', 'C': 'success', 'D': 'skipped'},
    )
    await test_skip(
        skip_nodes=['B', 'C'],
        assert_output={'A': ['A'], 'B': NotProcessed(), 'C': NotProcessed(), 'D': NotProcessed()},
        assert_status={'A': 'success', 'B': 'skipped', 'C': 'skipped', 'D': 'skipped'},
    )
    await test_skip(
        skip_nodes=['B', 'C', 'D'],
        assert_output={'A': ['A'], 'B': NotProcessed(), 'C': NotProcessed(), 'D': NotProcessed()},
        assert_status={'A': 'success', 'B': 'skipped', 'C': 'skipped', 'D': 'skipped'},
    )


async def return_test():
    # Change topology
    A.disconnect([B, C])
    B.disconnect([A, D])
    C.disconnect([A, D])
    D.disconnect([B, C])

    A.connect(B)
    A.connect(C)

    global SKIP_NODES
    SKIP_NODES = ['B']
    res = await A.run(NodeIO(
        source=NodeIOSource(session_id='session_2', execution_id=uuid.uuid4().hex, node=None),
        status=NodeIOStatus(),
        output=[],
    ))
    print(res)

asyncio.run(skip_test())
asyncio.run(return_test())