from dataclasses import dataclass, field, is_dataclass
from typing import Any, Literal, get_type_hints
from abc import ABC, abstractmethod
import dataclasses
import asyncio
import inspect
from nodesIO.engine.inputs_queue import NodeInputsQueue
from nodesIO.engine.workflow import Workflow
from nodesIO.models.node import (
    _NotProcessed,
    NodeExecutorContext,
    NodeIO,
    NodeIOStatus,
    NodeIOSource,
    NodeExecutorRouting,
    NodeExecutorInputs,
    NodeExecutorConfig,
)

@dataclass
class NodeInterface(ABC):
    @abstractmethod
    async def execute(self, ctx: NodeExecutorContext) -> Any:
        ...

@dataclass(kw_only=True)
class Node(NodeInterface):
    name: str
    config: NodeExecutorConfig = field(init=False, repr=False)
    _constructor_node: bool = field(default=True, repr=False)

    def __post_init__(self):
        self.config = self.config if hasattr(self, 'config') else NodeExecutorConfig()
        self._inputs_queue: NodeInputsQueue = NodeInputsQueue(node=self)
        self._input_nodes: list[Node] = []
        self._output_nodes: list[Node] = []
        self._running: bool = False
        
        if self._constructor_node:
            self._output_schema = get_type_hints(self.execute).get('return', Any)
            self._set_workflow()
            self._set_custom_data()
            self.run = self._run_in_session

    def _set_custom_data(self):
        self._custom_attr_names: list[str] = [n.name for n in dataclasses.fields(self)] + ['_output_schema']
        self._custom_attr_names.remove('config')
        self._custom_methods_names: list[str] = [
            name
            for name, obj in type(self).__dict__.items()
            if callable(obj)
            and not name.startswith("__")
            and name not in Node.__dict__
        ]
    
    def _set_workflow(self):
        if not hasattr(Node, 'workflow'):
            Node.workflow = Workflow()
        
        if self.name in [cn.name for cn in Node.workflow._constructor_nodes]:
            raise ValueError(f'Node name `{self.name}` already exist in Workflow')
        Node.workflow._constructor_nodes.append(self)
    
    def plot(self, mode: Literal['html', 'image'] = 'image', show_methods: bool = True, wait: float = 0.2):
        Node.workflow.plot(mode=mode, show_methods=show_methods, wait=wait)

    def connect(self, node: 'Node'):
        self._output_nodes.append(node)
        node._input_nodes.append(self)
        return node
    
    def disconnect(self, nodes: 'list[Node] | Node | Literal["all"]') -> None:
        if nodes == 'all':
            self._output_nodes = []
            self._input_nodes = []
            return 
        if isinstance(nodes, list):
            disconnected = nodes
        else:
            disconnected = [nodes]
        for node in disconnected:
            if node in self._output_nodes:
                self._output_nodes.remove(node)
            elif node in self._input_nodes:
                self._input_nodes.remove(node)
            else:
                raise ValueError(f'Node `{node.name}` is not connected to `{self.name}`')
        
    async def _start(self, source: NodeIOSource, inputs: list[NodeIO]) -> list[NodeIO]:
        session = Node.workflow.sessions[source.session_id]
        execution = session.executions[source.execution_id]

        ctx = NodeExecutorContext(
            inputs=NodeExecutorInputs(inputs),
            session=session,
            execution=execution,
            workflow=Node.workflow,
            routing=NodeExecutorRouting(
                choices={n.name: 'routed' for n in self._output_nodes},
                default_policy=self.config.routing_default_policy
            )
        )
        execution_message = ''

        any_stopped = any(r.status.execution == 'stopped' for r in inputs)
        all_skipped = all(r.status.execution == 'skipped' for r in inputs)
        if any_stopped or all_skipped:
            ctx.routing.clear()
            output = _NotProcessed
            execution_status = 'skipped'

        else:
            try:
                output = await self.execute(ctx)
                execution_status = 'success'
            except Exception as e:
                output = _NotProcessed
                execution_message = str(e)
                if self.config.error_default_policy == 'continue':
                    execution_status = 'failed'
                else: # self.config.error_default_policy == 'stop':
                    execution_status = 'stopped'

        result = NodeIO(
            source=source,
            status=NodeIOStatus(execution=execution_status, message=execution_message),
            output=output,
        )
        execution[self.name] = result

        forward_nodes = [
            node.run(
                input=NodeIO(
                    source=source,
                    status=NodeIOStatus(
                        execution=execution_status if ctx.routing.choices[node.name] == 'routed' else 'skipped',
                        message=execution_message,
                    ),
                    output=output,
                )
            ) for node in self._output_nodes
        ]
        if forward_nodes:
            return sum(await asyncio.gather(*forward_nodes), [])
        return [result]

    async def _run_in_session(self, input: NodeIO) -> list[NodeIO]:
        session = self.workflow._get_session(
            input.source.session_id, 
            input.source.execution_id
        )
        return await session.nodes[self.name].run(input)
    
    async def run(self, input: NodeIO) -> list[NodeIO]:
        if not Node.workflow.is_active:
            asyncio.create_task(Node.workflow.start_ttl_trigger())
            Node.workflow.is_active = True

        self._inputs_queue.put(NodeIO(
            source=input.source,
            status=input.status,
            output=input.output,
        ))
        
        if self._running:
            return []

        sid = input.source.session_id
        eid = input.source.execution_id
        
        self._running = True
        inputs = await self._inputs_queue.get(eid)
        result = await self._start(
            source=NodeIOSource(
                session_id=sid, 
                execution_id=eid, 
                node=self
            ),
            inputs=inputs,
        )
        self._running = False
        return result