from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from transports.base import BaseProvider, NonRetryableTransportError

if TYPE_CHECKING:
    from kernel.router import CapabilityRouter
from transports.cli_runner import CliSubprocessProvider
from transports.custom_loader import load_custom_providers
from transports.mcp_client import McpClientProvider
from transports.media_pool import MediaPoolProvider
from transports.openai_compat import OpenAICompatProvider

FORBIDDEN_SECRET_FIELDS = {"api_key", "secret", "password", "token", "bearer_token"}


def _assert_no_plaintext_secrets(provider_name: str, cfg: dict[str, Any]) -> None:
    """Enforce zero plaintext secrets in registry.yaml; only *_env variable names are allowed."""
    for key in cfg:
        if key.lower() in FORBIDDEN_SECRET_FIELDS:
            raise NonRetryableTransportError(
                f"Security policy violation in registry.yaml provider '{provider_name}': "
                f"plaintext field '{key}' is forbidden; use '{key}_env' to reference an environment variable."
            )


def instantiate_provider_from_spec(name: str, spec: dict[str, Any]) -> BaseProvider:
    _assert_no_plaintext_secrets(name, spec)
    kind = str(spec.get("type") or "").strip()

    if kind == "openai_compat":
        return OpenAICompatProvider(
            name=name,
            model=str(spec["model"]),
            base_url=spec.get("base_url"),
            base_url_env=spec.get("base_url_env"),
            api_key_env=str(spec.get("api_key_env") or "OPENAI_API_KEY"),
            input_cost_per_1m=float(spec.get("input_cost_per_1m", 0.0)),
            output_cost_per_1m=float(spec.get("output_cost_per_1m", 0.0)),
            timeout_sec=float(spec.get("timeout_sec", 120.0)),
            structured_mode=spec.get("structured_mode", "json_schema"),
        )

    if kind == "mcp":
        return McpClientProvider(
            name=name,
            transport=spec.get("transport", "streamable_http"),
            url=spec.get("url"),
            url_env=spec.get("url_env"),
            auth_token_env=spec.get("auth_token_env"),
            command=spec.get("command"),
            args=spec.get("args"),
            env_vars=spec.get("env_vars"),
            default_tool=spec.get("default_tool"),
            connect_timeout_sec=float(spec.get("connect_timeout_sec", 15.0)),
            call_timeout_sec=float(spec.get("call_timeout_sec", 120.0)),
        )

    if kind == "cli":
        preset = spec.get("preset")
        if preset == "agy_print":
            prov = CliSubprocessProvider.for_agy_print(
                name=name,
                binary=str(spec.get("binary", "agy")),
                model=str(spec.get("model", "gemini-4-neon-medium")),
                timeout_sec=float(spec.get("timeout_sec", 300.0)),
            )
        elif preset == "codex_exec":
            prov = CliSubprocessProvider.for_codex_exec(
                name=name,
                binary=str(spec.get("binary", "codex")),
                model=spec.get("model"),
                reasoning_effort=spec.get("reasoning_effort"),
                ignore_user_config=bool(spec.get("ignore_user_config", True)),
                timeout_sec=float(spec.get("timeout_sec", 300.0)),
            )
        elif preset == "grok_print":
            prov = CliSubprocessProvider.for_grok_print(
                name=name,
                binary=str(spec.get("binary", "grok")),
                model=spec.get("model"),
                timeout_sec=float(spec.get("timeout_sec", 3600.0)),
                max_turns=int(spec.get("max_turns", 8)),
            )
        else:
            prov = CliSubprocessProvider(
                name=name,
                command=list(spec["command"]),
                parser=spec.get("parser", "json_stdout"),
                stdin_field=spec.get("stdin_field", "prompt"),
                use_output_file=bool(spec.get("use_output_file", False)),
                timeout_sec=float(spec.get("timeout_sec", 180.0)),
            )
        if spec.get("mode") == "edge":
            prov.mode = "edge"
            prov.edge_url = spec.get("edge_url")
            prov.edge_token_env = str(spec.get("edge_token_env", "EDGE_AUTH_TOKEN"))
        return prov

    if kind == "media_pool":
        max_w = int(spec["max_workers"]) if "max_workers" in spec else None
        return MediaPoolProvider(name=name, max_workers=max_w)

    raise NonRetryableTransportError(f"Unknown provider type '{kind}' for '{name}' in registry.yaml")


def sync_router_from_registry(
    router: CapabilityRouter,
    *,
    custom_dir: str | Path | None = "plugins/custom",
    preserve_manual_providers: bool = True,
) -> int:
    """
    Load provider specs + custom plugins + declarative routes from `router.registry_path`
    and atomically advance the router snapshot.
    Respects `enabled: false` to reserve unconfigured providers without activating them.
    """
    if not router.registry_path.is_file():
        return router.get_status()["version"]

    raw = yaml.safe_load(router.registry_path.read_text(encoding="utf-8")) or {}
    provider_specs: dict[str, dict[str, Any]] = raw.get("providers") or {}
    limits: dict[str, int] = raw.get("concurrency_limits") or {}

    disabled_names: set[str] = set()
    for name, spec in provider_specs.items():
        _assert_no_plaintext_secrets(name, spec)
        if spec.get("enabled", True) is False:
            disabled_names.add(name)
            router._provider_registry.pop(name, None)
            continue
        if str(spec.get("type") or "").strip() == "custom":
            continue
        if preserve_manual_providers and name in router._provider_registry and spec.get("keep_existing"):
            continue
        prov = instantiate_provider_from_spec(name, spec)
        router.register_provider(name, prov, max_concurrency=int(limits.get(name, 10)))

    if custom_dir is not None:
        loaded_custom = load_custom_providers(custom_dir, router=None)
        for name, prov in loaded_custom.items():
            if name in disabled_names:
                continue
            router.register_provider(name, prov, max_concurrency=int(limits.get(name, 10)))

    return router.reload_from_yaml()
