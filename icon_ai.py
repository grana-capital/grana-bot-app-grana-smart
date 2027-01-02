"""The icon of a category, suggested by the model while the person types its name. No answer is fine: the page has its own list."""
import json
import os
import re
import time

from .core import app, plugin
from .edits import ICON_LIST, icon_ok

TASK, WAIT = "category_icon", 5
KIND = {"DEBIT": "despesa", "CREDIT": "receita", "BIDIRECTIONAL": "despesa e receita"}
# the machine's key only works at Grana Bot's address. Without base_url the engine goes straight to OpenRouter, gets a 401 and sets the key
# aside, and the chat uses the same key
ROUTE = {"base_url": os.environ.get("OPENROUTER_BASE_URL", ""), "key_env": "OPENROUTER_API_KEY"}
plugin.auxiliary_task(TASK, display_name="Ícone da categoria", description="Escolhe o ícone de uma categoria nova",
                      defaults={"provider": "openrouter", "model": "~deepseek/deepseek-flash-latest", "timeout": WAIT, **ROUTE,
                                "extra_body": {"reasoning": {"enabled": False}}})


def _question(name: str, kind: str, about: str) -> str:
    return ("Você escolhe o ícone de uma categoria de gastos de um app de finanças pessoais, no Brasil.\n"
            f"Nome da categoria: {json.dumps(name, ensure_ascii=False)}\nTipo: {KIND.get(kind, 'despesa')}\n"
            + (f"O que a pessoa contou que entra nela: {json.dumps(about, ensure_ascii=False)}\n" if about else "")
            + "Ícones possíveis (nome: o que é):\n" + "\n".join(f"{n}: {label}" for n, label in ICON_LIST)
            + "\n\nRegras:\n"
            "- Escolha o ícone que melhor diz o assunto da categoria. Use só um nome da lista, exatamente como está.\n"
            "- certeza = false só quando o nome sozinho não diz assunto nenhum: nome de gente ou de bicho, apelido, sigla "
            "que você não conhece, nome de projeto. Nesse caso, não chute: use \"sem-categoria\".\n"
            "- Basta uma palavra que diga o assunto para certeza ser true (\"Presente da Lia\" é presente). Marca, sigla e "
            "gíria conhecidas também valem (\"IPTU\", \"busão\"), e nomes como \"Diversos\".\n"
            + ("- A pessoa contou o que entra nela: certeza é sempre true; escolha pelo que ela contou.\n" if about else "")
            + 'Responda só JSON: {"icone": "nome-da-lista", "certeza": true}')


def _read(text: str, about: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m[0]) if m else {}
    except ValueError:
        d = {}
    if not icon_ok(d.get("icone")):
        return {}
    sure = bool(about) or d.get("certeza") is not False
    return {"icone": d["icone"] if sure else "sem-categoria", "certeza": sure}


@plugin.rpc("suggest_icon")
def suggest_icon(ctx, params):
    name, about = (re.sub(r"\s+", " ", str(params.get(k) or "")).strip()[:n] for k, n in (("nome", 50), ("descricao", 200)))
    if len(name) < 2 or not ROUTE["base_url"]:
        return {}
    t0, out = time.time(), {}
    try:
        out = _read(ctx.services.llm.complete([{"role": "user", "content": _question(name, str(params.get("direcao") or "DEBIT"), about)}],
                                              task=TASK, purpose=TASK, temperature=0, max_tokens=60, timeout=WAIT), about)
    except Exception as e:      # slow, out of credit, model down: none of it stops the person from creating the category
        app.log(event="icon_ai_error", reason=type(e).__name__)
    app.log(event="icon_ai", found=bool(out), s=round(time.time() - t0, 2))
    return out
