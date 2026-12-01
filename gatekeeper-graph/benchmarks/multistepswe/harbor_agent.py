"""Use Gatekeeper workspace memory before each native Harbor Codex turn."""

from __future__ import annotations

import json
import shutil
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory

from harbor.agents.installed.codex import Codex
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.settings import Budget
from gatekeeper_graph.memory.turn import Prepared, prepare

EXCLUDES = [".git", "build", "target", "node_modules", "*.jar", "*.tgz", "*.zip"]
CONTEXT_BUDGET = Budget(files=32, depth=3, nodes=60, tokens=1100)


class GatekeeperCodex(Codex):
    @staticmethod
    def name() -> str:
        return "gatekeeper-codex"

    @cached_property
    def snapshot_directory(self) -> TemporaryDirectory[str]:
        return TemporaryDirectory(prefix="gatekeeper-harbor-")

    async def retrieve(self, environment: BaseEnvironment, instruction: str) -> Prepared:
        source = environment.task_env_config.workdir
        if not source:
            raise ValueError("The benchmark task must declare its workspace directory")
        root = Path(self.snapshot_directory.name) / "workspace"
        memory = Memory(self.logs_dir.parent / "gatekeeper.sqlite3", root, self.name())
        try:
            await environment.download_dir_with_exclusions(
                source_dir=source,
                target_dir=root,
                exclude=EXCLUDES,
            )
            return prepare(memory, instruction, CONTEXT_BUDGET)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        prepared = await self.retrieve(environment, instruction)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        (self.logs_dir / "gatekeeper-context.json").write_text(
            json.dumps(
                {
                    "context": prepared.context,
                    "seeds": prepared.seeds,
                    "expanded_paths": prepared.paths,
                    "metrics": prepared.metrics,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        if prepared.context:
            instruction += (
                "\n\nVerify this Gatekeeper repository context against the source.\n\n"
                + prepared.context
            )
        await super().run(instruction, environment, context)
