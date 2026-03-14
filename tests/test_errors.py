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
        await asyncio.sleep(random.random()*0.2) # to test random execution order
        if self.name in FAIL_ON_NODES:
            raise ValueError(f'{self.name} 💥')
        return sum(ctx.inputs.outputs, []) + [self.name] # flatten

A = Concatenator(name='A')
B = Concatenator(name='B')
C = Concatenator(name='C')
D = Concatenator(name='D')

A.connect(B)
A.connect(C)
B.connect(D)
C.connect(D)

FAIL_ON_NODES = []
SESSION_ID = 'session_1'

def nodeio_gen(execution_id: str):
    return NodeIO(
        source=NodeIOSource(session_id=SESSION_ID, execution_id=execution_id, node=None),
        status=NodeIOStatus(),
        output=[],
    )

def set_error_default_policy(policy: Literal['continue', 'stop']):
    for node in Node.workflow.sessions[SESSION_ID].nodes.values():
        node.config.error_default_policy = policy

async def create_session(nodeio: NodeIO):
    global FAIL_ON_NODES
    FAIL_ON_NODES = []
    await A.run(nodeio)

async def test_stop(
        error_in: list[str], 
        assert_executed_nodes: set[str], 
        assert_status: dict[str, str]
    ):
    global FAIL_ON_NODES
    FAIL_ON_NODES = error_in
    set_error_default_policy('stop')
    execution_id = uuid.uuid4().hex
    await A.run(nodeio_gen(execution_id))
    executions = Node.workflow.sessions[SESSION_ID].executions[execution_id]

    assert set(executions.nodes) == assert_executed_nodes, set(executions.nodes)
    for nodeio in executions.nodes.values():
        if nodeio.source.node is None:
            continue
        assert nodeio.status.execution == assert_status[nodeio.source.node.name], nodeio.status.execution


async def test_continue(
        error_in: list[str], 
        assert_executed_nodes: set[str], 
        assert_output: dict[str, Any],
        assert_status: dict[str, str],
    ):
    global FAIL_ON_NODES
    FAIL_ON_NODES = error_in
    set_error_default_policy('continue')
    execution_id = uuid.uuid4().hex
    res = (await A.run(nodeio_gen(execution_id)))[0]
    executions = Node.workflow.sessions[SESSION_ID].executions[execution_id]
    # print(executions)
    assert set(executions.nodes) == assert_executed_nodes, set(executions.nodes)
    for nodeio in executions.nodes.values():
        if nodeio.source.node is None:
            continue
        assert nodeio.status.execution == assert_status[nodeio.source.node.name], nodeio.status.execution
        assert nodeio.output == assert_output[nodeio.source.node.name], f'{error_in=}, {nodeio.source.node.name}: {nodeio.output}'



async def main():
    await create_session(nodeio_gen('exec_1'))

    await test_stop(
        error_in=['A'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'stopped', 'B': 'skipped', 'C': 'skipped', 'D': 'skipped'}
    )
    await test_stop(
        error_in=['B'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'},
        assert_status={'A': 'success', 'B': 'stopped', 'C': 'success', 'D': 'skipped'}
    )
    await test_stop(
        error_in=['C'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'success', 'B': 'success', 'C': 'stopped', 'D': 'skipped'}
    )
    await test_stop(
        error_in=['D'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'success', 'B': 'success', 'C': 'success', 'D': 'stopped'}
    )
    await test_stop(
        error_in=['B', 'C'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'success', 'B': 'stopped', 'C': 'stopped', 'D': 'skipped'}
    )


    await test_continue(
        error_in=['A'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'failed', 'B': 'success', 'C': 'success', 'D': 'success'},
        assert_output={'A': NotProcessed(), 'B': ['B'], 'C': ['C'], 'D': ['B', 'C', 'D']},
    )
    await test_continue(
        error_in=['B'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'},
        assert_status={'A': 'success', 'B': 'failed', 'C': 'success', 'D': 'success'},
        assert_output={'A': ['A'], 'B': NotProcessed(), 'C': ['A', 'C'], 'D': ['A', 'C', 'D']},
    )
    await test_continue(
        error_in=['C'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'success', 'B': 'success', 'C': 'failed', 'D': 'success'},
        assert_output={'A': ['A'], 'B': ['A', 'B'], 'C': NotProcessed(), 'D': ['A', 'B', 'D']},
    )
    await test_continue(
        error_in=['D'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'success', 'B': 'success', 'C': 'success', 'D': 'failed'},
        assert_output={'A': ['A'], 'B': ['A', 'B'], 'C': ['A', 'C'], 'D': NotProcessed()},
    )
    await test_continue(
        error_in=['B', 'C'], 
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'success', 'B': 'failed', 'C': 'failed', 'D': 'success'},
        assert_output={'A': ['A'], 'B': NotProcessed(), 'C': NotProcessed(), 'D': ['D']},
    )
    await test_continue(
        error_in=['B', 'C', 'D'],
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'success', 'B': 'failed', 'C': 'failed', 'D': 'failed'},
        assert_output={'A': ['A'], 'B': NotProcessed(), 'C': NotProcessed(), 'D': NotProcessed()},
    )
    await test_continue(
        error_in=['A', 'B'],
        assert_executed_nodes={'A', 'B', 'C', 'D'}, 
        assert_status={'A': 'failed', 'B': 'failed', 'C': 'success', 'D': 'success'},
        assert_output={'A': NotProcessed(), 'B': NotProcessed(), 'C': ['C'], 'D': ['C', 'D']},
    )


asyncio.run(main())
