"""What the pages call, against a fake account. Nothing leaves this computer. Run with: app testar"""
import importlib
import os
from types import SimpleNamespace

import grana_kit
import grana_test

OLD, DOWN = {"n": 0, "ok": False}, {"st": 0}
T = "6b0e85f6d07cf38a1fa90001"


def account(name, params=None):
    OLD["n"] += 1
    if not OLD["ok"]:
        raise RuntimeError("down")
    return {"icones": {"Lazer": "viagem", "Casa": "aluguel"}}


grana_kit.account = account
os.environ["OPENROUTER_BASE_URL"] = "http://127.0.0.1:9/llm/v1"
app = grana_test.load(__file__)
ok = app.ok
core, screens, edits = (importlib.import_module(f"{app.plugin.__name__}.{m}") for m in ("core", "screens", "edits"))
SENT = []
CATS = [{"_id": "c" * 23 + "1", "name": "Casa", "direction": "DEBIT"}]
CATS[0]["_id"] = "0" * 23 + "1"


def request(method, path, params=None, body=None, timeout=30):
    if DOWN["st"] == -1:
        raise core.NoAnswer()
    if DOWN["st"] == 401:
        raise grana_kit.AppError("not_connected", core.RECONNECT)
    if DOWN["st"]:
        return DOWN["st"], {}
    if method != "GET" and path != "/categories/transactions":
        SENT.append((method, path, body))
    if path == "/categories":
        return 200, CATS
    if path == "/categories/transactions":
        return 201, {"transactions": [{"_id": T, "amount": -10, "description": "Padaria", "categorization": {"category": "Casa"}}]}
    if path == "/payments/transfers/history":
        return 200, {"summary": {"timesPaid": 2}, "recipients": [{"receiverName": "Ana", "timesTransferred": 2, "receiverPixKey": "a@b.com"}],
                     "recentTransfers": [{"transferId": "t1", "receiverName": None, "amount": 10, "status": "FAILED", "reason": "Saldo insuficiente"}]}
    if path == "/financial-data/sync" and method == "POST":
        return 429, {"message": "Há pouco.", "nextAllowedAt": "2099-01-01T00:00:00Z"}
    return 200, {}


screens.request = request
pages = importlib.import_module(f"{app.plugin.__name__}.pages")
pages.request = request

d = app.service("transactions", periodo="CURRENT_MONTH")
ok("transações no formato da página", d["itens"][0]["descricao"] == "Padaria" and d["itens"][0]["valor"] == -10, d)
ok("sem ler os ícones de antes, a página abre e nada é gravado", d["icones"] == {} and not edits.ICONS.path.exists())
app.service("keep_icon", nome="Casa", icone="moradia")
ok("ícone novo não apaga os de antes que ainda não vieram", not edits.ICONS.path.exists())
OLD["ok"] = True
ok("ícones de antes vêm, e só os que existem", app.service("transactions")["icones"] == {"Lazer": "viagem", "Casa": "aluguel"})
n = OLD["n"]
app.service("keep_icon", nome="Casa", icone="moradia")
ok("vêm uma vez só, e a troca vale", app.service("categories")["icones"]["Casa"] == "moradia" and OLD["n"] == n)
ok("categoria que mudou de nome leva o ícone", app.service("edit_category", id=CATS[0]["_id"], nome="lar", descricao="x", direcao="DEBIT", icone="moradia")["ok"]
   and edits.icons() == {"Lazer": "viagem", "Lar": "moradia"}, edits.icons())
d = app.service("payments")
ok("pagamentos no formato da página", d["vezes_pago"] == 2 and d["favorecidos"][0]["chave"] == "a@b.com" and d["recentes"][0]["nome"] == "—"
   and d["recentes"][0]["motivo"] == "Saldo insuficiente" and (app.plugin.app.shared / "payments.json").is_file(), d)
ok("período inválido é recusado", app.service("categories", periodo="XX")["error"]["code"] == "invalid")
SENT.clear()
ok("edição inválida não chega à conta", app.service("hide", ids=["x"])["error"]["code"] == "invalid" and not SENT)
ok("edição chega à conta", app.service("hide", ids=[T])["ok"] and SENT == [("PATCH", "/transactions/hide", {"ids": [T]})])
e = app.service("update_banks")["error"]
ok("recusa traz o motivo e a hora", e["message"] == "Há pouco." and e["pode_de_novo_em"].startswith("2099"), e)
for st in (-1, 500):
    DOWN["st"] = st
    ok(f"conta sem resposta ({st}) não vira lista vazia", all(app.service(x)["error"]["code"] == "unreachable" for x in ("transactions", "categories", "pace", "statement", "banks", "payments")))
    ok(f"edição sem resposta ({st}) é contada", "Não consegui" in app.service("hide", ids=[T])["error"]["message"])
DOWN["st"] = 401
ok("o aviso de acesso vencido fala com a pessoa, na leitura e na edição", all("Diga ao usuário" not in e["message"] and "reconectar" in e["message"]
   for e in (app.service("overview")["error"], app.service("transactions")["error"], app.service("hide", ids=[T])["error"])))
ok("acesso vencido pede para reconectar", all(app.service(x).get("connected") is False for x in ("overview", "transactions", "banks", "sync_status", "payments")))
DOWN["st"] = 0
ai = importlib.import_module(f"{app.plugin.__name__}.icon_ai")


def suggest(reply, **p):
    def complete(messages, **k):
        if isinstance(reply, Exception):
            raise reply
        return reply
    return ai.suggest_icon(SimpleNamespace(services=SimpleNamespace(llm=SimpleNamespace(complete=complete))), p)


task = next(x for x in app.plugin.plugin.extensions if type(x).__name__ == "AuxiliaryTask").defaults
ok("o modelo é chamado pelo endereço da máquina", task["base_url"] == os.environ["OPENROUTER_BASE_URL"] and task["key_env"] == "OPENROUTER_API_KEY")
ok("ícone sugerido pelo modelo", suggest('{"icone": "aluguel", "certeza": true}', nome="Aluguel") == {"icone": "aluguel", "certeza": True})
ok("na dúvida, não chuta", suggest('{"icone": "aluguel", "certeza": false}', nome="Lia") == {"icone": "sem-categoria", "certeza": False})
ok("com a explicação da pessoa, não há dúvida", suggest('x {"icone": "aluguel", "certeza": false}', nome="Lia", descricao="casa")["certeza"])
ok("ícone inventado, texto solto ou modelo fora: sem sugestão", [suggest(r, nome="Casa") for r in ('{"icone": "zzz"}', "não sei", "", TimeoutError())] == [{}] * 4)
ok("nome curto nem pergunta", suggest(AssertionError(), nome="a") == {} and app.service("suggest_icon", nome="Casa") == {})
kept = lambda: sorted(p.name for p in grana_kit.Path(screens.app.shared).glob("*"))  # noqa: E731
for p in screens.app.shared.glob("*"):
    p.unlink()
d = app.service("transactions", periodo="CURRENT_MONTH", pagina=1, por_pagina=50, extras=1)
ok("a abertura deixa a cópia, igual à resposta", kept() == ["transactions.extras-1.pagina-1.periodo-CURRENT_MONTH.por_pagina-50.json"]
   and __import__("json").loads((screens.app.shared / kept()[0]).read_text("utf-8")) == d, kept())
app.service("transactions", texto="padaria")
app.service("transactions", periodo="CURRENT_MONTH", pagina=2)
app.service("transactions", periodo="../x")
ok("busca, outra página e valor estranho não deixam cópia", len(kept()) == 1, kept())
DOWN["st"] = 500
app.service("transactions", periodo="CURRENT_MONTH", pagina=1, por_pagina=50, extras=1)
ok("falha não apaga a cópia boa", __import__("json").loads((screens.app.shared / kept()[0]).read_text("utf-8")) == d)
DOWN["st"] = 0
ok("nada aqui chama pagamento", not any("payment" in p for _, p, _ in SENT))
app.end()
