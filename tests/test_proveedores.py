from __future__ import annotations

import json
from types import SimpleNamespace as NS

import httpx
import pytest

from agentica.config import ProveedorCfg
from agentica.proveedores import EspecHerramienta, ResultadoHerramienta
from agentica.proveedores.anthropic_claude import BETA_FALLBACK, ProveedorClaude
from agentica.proveedores.mock import instancia_de_esquema
from agentica.proveedores.openai_compat import ProveedorOpenAICompat

HERR = [EspecHerramienta("calcular", "Calcula", {"type": "object", "properties": {"e": {"type": "string"}}})]


class ClienteFalso:
    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas: list[tuple[str, dict]] = []
        self.messages = NS(create=lambda **kw: self._crear("messages", kw))
        self.beta = NS(messages=NS(create=lambda **kw: self._crear("beta", kw)))

    def _crear(self, via, kw):
        self.llamadas.append((via, kw))
        return self.respuestas.pop(0)


def resp(content, stop="end_turn", model="claude-opus-5-5"):
    return NS(content=content, stop_reason=stop, model=model, stop_details=None,
              usage=NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=0))


def test_claude_herramientas_esquema_y_fallback():
    cli = ClienteFalso([
        resp([NS(type="text", text="Voy a calcular"), NS(type="tool_use", id="t1", name="calcular",
                                                         input={"e": "2+2"})], stop="tool_use"),
        resp([NS(type="text", text='{"r": 4}')]),
    ])
    p = ProveedorClaude(ProveedorCfg(tipo="anthropic"), cliente=cli)
    conv = p.nueva_conversacion("Eres útil", "¿2+2?")
    esquema = {"type": "object", "properties": {"r": {"type": "integer"}}, "required": ["r"],
               "additionalProperties": False}
    paso = p.paso(conv, "claude-opus-5-5", HERR, max_tokens=1000, esfuerzo="high", esquema=esquema, agente="a")
    assert paso.fin == "herramientas" and paso.llamadas[0].argumentos == {"e": "2+2"}
    via, kw = cli.llamadas[0]
    assert via == "beta" and kw["betas"] == [BETA_FALLBACK] and kw["fallbacks"] == "default"
    assert kw["output_config"] == {"effort": "high", "format": {"type": "json_schema", "schema": esquema}}
    assert kw["tools"][0]["input_schema"] == HERR[0].esquema and kw["system"] == "Eres útil"
    assert "temperature" not in kw and "thinking" not in kw and "tool_choice" not in kw
    p.anadir_resultados(conv, [ResultadoHerramienta("t1", "4")])
    paso = p.paso(conv, "claude-opus-5-5", HERR, max_tokens=1000, esfuerzo=None, esquema=esquema, agente="a")
    assert paso.datos == {"r": 4} and paso.uso.entrada == 100
    roles = [m["role"] for m in conv.mensajes]
    assert roles == ["user", "assistant", "user", "assistant"]
    assert conv.mensajes[2]["content"][0] == {"type": "tool_result", "tool_use_id": "t1", "content": "4",
                                              "is_error": False}


def test_claude_sin_fallback_en_modelos_que_no_lo_admiten_ni_en_bedrock():
    cli = ClienteFalso([resp([NS(type="text", text="ok")], model="claude-haiku-5-5")])
    p = ProveedorClaude(ProveedorCfg(tipo="anthropic"), cliente=cli)
    p.paso(p.nueva_conversacion("", "hola"), "claude-haiku-5-5", [], max_tokens=10, esfuerzo=None, esquema=None,
           agente="a")
    assert cli.llamadas[0][0] == "messages"
    cli = ClienteFalso([resp([NS(type="text", text="ok")])])
    p = ProveedorClaude(ProveedorCfg(tipo="bedrock", region="eu-west-1"), cliente=cli)
    p.paso(p.nueva_conversacion("", "hola"), "claude-opus-5-5", [], max_tokens=10, esfuerzo=None, esquema=None,
           agente="a")
    via, kw = cli.llamadas[0]
    assert via == "messages" and kw["model"] == "anthropic.claude-opus-5-5" and "system" not in kw


def test_claude_rechazo_y_pausa():
    r = resp([], stop="refusal")
    r.stop_details = NS(category="cyber", explanation="no")
    cli = ClienteFalso([r, resp([], stop="pause_turn")])
    p = ProveedorClaude(ProveedorCfg(tipo="anthropic"), cliente=cli)
    conv = p.nueva_conversacion("", "x")
    paso = p.paso(conv, "claude-opus-5-5", [], max_tokens=10, esfuerzo=None, esquema=None, agente="a")
    assert paso.fin == "rechazo" and paso.detalle.startswith("cyber")
    assert p.paso(conv, "claude-opus-5-5", [], max_tokens=10, esfuerzo=None, esquema=None, agente="a").fin == "pausa"


def test_openai_compat():
    peticiones = []

    def manejar(req: httpx.Request) -> httpx.Response:
        cuerpo = json.loads(req.content)
        peticiones.append((req, cuerpo))
        if len(peticiones) == 1:
            msg = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "calcular", "arguments": '{"e": "1+1"}'}}]}
            return httpx.Response(200, json={"model": "m", "choices": [{"message": msg, "finish_reason": "tool_calls"}],
                                             "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
        return httpx.Response(200, json={"model": "m", "choices": [{"message": {"role": "assistant",
                                                                                 "content": "2"},
                                                                     "finish_reason": "stop"}]})

    cfg = ProveedorCfg(tipo="openai_compat", base_url="http://llm/v1", parametros={"api-version": "2025-01-01"})
    p = ProveedorOpenAICompat(cfg, cliente=httpx.Client(base_url="http://llm/v1",
                                                         transport=httpx.MockTransport(manejar)))
    conv = p.nueva_conversacion("sis", "1+1")
    paso = p.paso(conv, "m", HERR, max_tokens=50, esfuerzo=None, esquema=None, agente="a")
    assert paso.llamadas[0].argumentos == {"e": "1+1"} and paso.uso.salida == 3
    req, cuerpo = peticiones[0]
    assert req.url.params["api-version"] == "2025-01-01"
    assert cuerpo["messages"][0] == {"role": "system", "content": "sis"}
    assert cuerpo["tools"][0]["function"]["name"] == "calcular"
    p.anadir_resultados(conv, [ResultadoHerramienta("c1", "2")])
    assert p.paso(conv, "m", HERR, max_tokens=50, esfuerzo=None, esquema=None, agente="a").texto == "2"
    assert peticiones[1][1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "2"}


@pytest.mark.parametrize("n, esperado", [(0, {"a": "x", "b": False, "c": ["c-0", "c-1"]}),
                                         (1, {"a": "y", "b": True, "c": ["c-1", "c-2"]})])
def test_instancias_deterministas_del_simulado(n, esperado):
    esquema = {"type": "object", "properties": {"a": {"enum": ["x", "y"]}, "b": {"type": "boolean"},
                                                 "c": {"type": "array", "items": {"type": "string"}}}}
    assert instancia_de_esquema(esquema, n) == esperado


def test_claude_por_databricks(monkeypatch, tmp_path):
    # Nombre de endpoint con prefijo, sin fallback de Anthropic y salida estructurada nativa.
    cli = ClienteFalso([resp([NS(type="text", text='{"ok": true}')], model="databricks-claude-opus-5-5")])
    p = ProveedorClaude(ProveedorCfg(tipo="databricks", base_url="https://adb-1.azuredatabricks.net"), cliente=cli)
    paso = p.paso(p.nueva_conversacion("", "hola"), "claude-opus-5-5", [], max_tokens=10, esfuerzo=None,
                  esquema={"type": "object", "properties": {"ok": {"type": "boolean"}}}, agente="a")
    via, kw = cli.llamadas[0]
    assert via == "messages" and kw["model"] == "databricks-claude-opus-5-5"
    assert kw["output_config"]["format"]["type"] == "json_schema" and paso.datos == {"ok": True}
    # Cliente real: URL de la API nativa y token del perfil de ~/.databrickscfg.
    cfgfile = tmp_path / "databrickscfg"
    cfgfile.write_text("[mi_perfil]\nhost = https://adb-1.azuredatabricks.net\ntoken = dapi-falso\n")
    monkeypatch.setenv("DATABRICKS_CONFIG_FILE", str(cfgfile))
    pytest.importorskip("anthropic")
    real = ProveedorClaude(ProveedorCfg(tipo="databricks", base_url="https://adb-1.azuredatabricks.net/",
                                        api_key="databricks:mi_perfil")).cliente
    assert str(real.base_url).rstrip("/") == "https://adb-1.azuredatabricks.net/serving-endpoints/anthropic"
    assert real.auth_token == "dapi-falso"


class APITimeoutError(Exception):
    pass


class ErrorHTTP(Exception):
    def __init__(self, estado):
        super().__init__(f"HTTP {estado}")
        self.status_code = estado


class ClienteQueFalla(ClienteFalso):
    def __init__(self, fallos, respuestas):
        super().__init__(respuestas)
        self.fallos = list(fallos)

    def _crear(self, via, kw):
        if self.fallos:
            raise self.fallos.pop(0)
        return super()._crear(via, kw)


def test_claude_reintentos_trazados(monkeypatch):
    monkeypatch.setattr("agentica.proveedores.anthropic_claude.time.sleep", lambda s: None)
    cli = ClienteQueFalla([APITimeoutError(), ErrorHTTP(429)], [resp([NS(type="text", text="ok")])])
    p = ProveedorClaude(ProveedorCfg(tipo="databricks", base_url="https://adb-1.azuredatabricks.net",
                                     reintentos=2), cliente=cli)
    paso = p.paso(p.nueva_conversacion("", "hola"), "claude-haiku-5-5", [], max_tokens=10, esfuerzo=None,
                  esquema=None, agente="a")
    assert paso.texto == "ok" and paso.reintentos == ["tiempo", "http_429"]
    # Sin reintentos disponibles, o con un error no transitorio, el error sube.
    cli = ClienteQueFalla([APITimeoutError()], [resp([NS(type="text", text="ok")])])
    p = ProveedorClaude(ProveedorCfg(tipo="anthropic", reintentos=0), cliente=cli)
    with pytest.raises(APITimeoutError):
        p.paso(p.nueva_conversacion("", "hola"), "claude-haiku-5-5", [], max_tokens=10, esfuerzo=None,
               esquema=None, agente="a")
    cli = ClienteQueFalla([ErrorHTTP(400)], [resp([NS(type="text", text="ok")])])
    p = ProveedorClaude(ProveedorCfg(tipo="anthropic", reintentos=3), cliente=cli)
    with pytest.raises(ErrorHTTP):
        p.paso(p.nueva_conversacion("", "hola"), "claude-haiku-5-5", [], max_tokens=10, esfuerzo=None,
               esquema=None, agente="a")


def test_claude_cliente_sin_reintentos_del_sdk(monkeypatch):
    pytest.importorskip("anthropic")
    monkeypatch.setenv("DATABRICKS_TOKEN", "dapi-falso")
    real = ProveedorClaude(ProveedorCfg(tipo="databricks", base_url="https://adb-1.azuredatabricks.net",
                                        timeout_s=45), cliente=None)
    cli = real.cliente
    assert cli.max_retries == 0 and cli.timeout == 45
