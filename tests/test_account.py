"""The tools against a fake account on localhost. No real account, no Pix. Run with: app testar"""
import importlib
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import grana_test

HOME = Path(os.environ["HERMES_HOME"])
(HOME / "pagamentos").mkdir(parents=True)
(HOME / "pagamentos" / "limites.json").write_text('{"por_transacao": 500, "por_dia": 1000}')      # from before this was an app

NU, ITAU, ITAU2 = "AA-1", "bb-2", "cc-3"
CALLS, ANSWER, TOKEN = [], {}, {"good": "new", "router": "new"}
CATS = [{"_id": "c1", "name": "Alimentação", "budget": 100}, {"_id": "c2", "name": "Lazer"}]


def route(method, path, body):
    if (method, path) in ANSWER:
        return ANSWER[method, path]
    if path == "/dashboard":
        return 200, {"bankAccounts": {"items": [{"id": "o1", "name": "Nubank", "kind": "CHECKING", "balance": 10, "syncedAt": "2026-12-30T01:02:05Z"}]},
                     "creditCards": {"items": [{"name": "Visa", "amountUsed": 9}]}}
    if path == "/categories":
        return 200, CATS
    if path == "/categories/budgets":
        for b in body["budgets"]:
            next(c for c in CATS if c["_id"] == b["categoryId"])["budget"] = b["budget"]
        return 201, {}
    if path == "/categories/transactions/review":
        return 200, [{"_id": "t1"}, {"_id": "t9", "title": "parecida"}]
    if path == "/categories/transactions":
        return 200, {"items": [{"_id": f"t{i}", "icon": "x", "amount": i} for i in range(45)]}
    if path in ("/transactions/comment", "/transactions/hide", "/transactions/unhide"):
        return 200, {"modifiedCount": 1}
    if path == "/financial-data/participants":
        return 200, [{"tradeName": "Nubank"}, {"tradeName": "Itaú Unibanco"}]
    if path == "/financial-data/sync" and method == "GET":
        return 200, {"consents": [{"consentExternalId": NU, "name": "Nubank", "updating": True}, {"consentExternalId": ITAU, "name": "Itaú", "failed": True},
                                  {"consentExternalId": ITAU2, "name": "Itaú Empresas"}]}
    if path == "/financial-data/sync":
        return 202, {"consents": [{"consentExternalId": NU, "accepted": True}, {"consentExternalId": ITAU, "accepted": False, "message": "Há pouco.",
                                                                                  "nextAllowedAt": "2026-12-30T01:30:00.000Z"}]}
    if path == "/financial-data/sync/usage":
        return 200, {"consents": [{"consentExternalId": NU, "usage": [{"action": "account-balance", "used": 30, "limit": 30, "nextAllowedAt": "2099-01-01T03:00:00Z"}]}]}
    if path == "/payments/transfers":
        return 201, {"id": "t1", "publicId": "p1", "url": "https://granasmart.com.br/autorizar/p1", "amount": body.get("amount"), "origin": body["origin"],
                     **{k: v for k, v in body.items() if k.startswith("destination")}}
    if path == "/payments/transfers/history":
        return 200, {"recentTransfers": [{"transferId": "t0", "status": "COMPLETED", "amount": 62.9}, {"transferId": "t2", "status": "PENDING"}]}
    if path == "/payments/jsr-links":
        return 200, [{"participantId": "p", "bank": "Itaú"}]
    return 200, {"path": path}


class Account(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _do(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path, _, query = self.path.partition("?")
        ok = self.headers["Authorization"] == "Bearer " + TOKEN["good"]
        CALLS.append((self.command, path, json.loads(raw) if raw else None, query))
        a = route(self.command, path, CALLS[-1][2]) if ok else (401, {})
        if a == "drop":
            self.connection.close()
            return
        self.send_response(a[0])
        self.end_headers()
        self.wfile.write(json.dumps(a[1]).encode())
    do_GET = do_POST = do_PATCH = _do


srv = HTTPServer(("127.0.0.1", 0), Account)
threading.Thread(target=srv.serve_forever, daemon=True).start()
app = grana_test.load(__file__)
ok, tool = app.ok, app.tool
ROUTER = {"down": False}


def post(path, body, timeout=60):
    if ROUTER["down"]:
        raise OSError
    assert path == "gstoken", path      # the Pix is followed here, not by Grana Bot
    return 200, {"token": TOKEN["router"], "base": f"http://127.0.0.1:{srv.server_port}"}


grana_test.grana_kit.post = post
did = lambda p: [c for c in CALLS if c[1] == p]      # noqa: E731

FILE = HOME / ".granasmart_token"
print("1) acesso")
ok("29 ferramentas e as duas skills", len(app.tools) == 29 and sorted(app.skills) == ["conta", "pagamentos"], (len(app.tools), app.skills))
ok("lê", tool("resumo_financeiro")["bankAccounts"]["items"][0]["name"] == "Nubank")
ok("não cria o arquivo de acesso", not FILE.exists())
FILE.write_text("new")
TOKEN.update(good="newer", router="newer")
CALLS.clear()
ok("acesso renovado: repete uma vez e passa", "bankAccounts" in tool("resumo_financeiro") and len(CALLS) == 2)
ok("arquivo que os scripts da pessoa leem fica em dia", FILE.read_text() == "newer" and FILE.stat().st_mode & 0o77 == 0)
TOKEN["good"] = "other"
CALLS.clear()
r = tool("resumo_financeiro")
ok("sem acesso novo: pede para reconectar, sem repetir", r["code"] == "not_connected" and "reconectar" in r["error"] and len(CALLS) == 1, r)
ROUTER["down"] = True
ok("servidor fora: não diz que expirou", tool("resumo_financeiro")["code"] == "unreachable")
ROUTER["down"], TOKEN["router"] = False, "other"
ok("volta sozinho depois", "bankAccounts" in tool("resumo_financeiro"))

print("2) gastos e edição")
r = tool("buscar_transacoes", de="2026-12-01", ate="2026-12-31", texto="café", incluir_ocultas=True)
ok("busca: filtro certo, id para editar, lista cortada", did("/categories/transactions")[-1][2]["filter"] == {
    "datetime": {"from": "2026-12-01", "to": "2026-12-31"}, "visibility": "all", "search": "café"} and r["items"][0] == {"id": "t0", "amount": 0}
    and r["items"][-1] == {"_omitidos": 5}, r)
ok("data em outro formato é recusada", tool("gastos_por_categoria", de="01/12/2026", ate="2026-12-31")["error_type"] == "invalid_arguments")
ok("período vai na consulta", tool("gastos_por_categoria", de="2026-12-01", ate="2026-12-31") and did("/categories/stats")[-1][3] == "from=2026-12-01&to=2026-12-31")
ok("comentário longo não sai", tool("comentar_transacao", id="t1", comentario="x" * 101)["code"] == "too_long" and not did("/transactions/comment"))
ok("comentário vazio apaga", tool("comentar_transacao", id="t1", comentario="") == {"ok": True, "alteradas": 1})
ANSWER["PATCH", "/transactions/hide"] = 200, {"modifiedCount": 0}
ok("nada mudou: avisa", tool("ocultar_transacoes", ids=["t1"])["alteradas"] == 0 and tool("ocultar_transacoes", ids=["t1"], ocultar=False)["ok"])
ok("categoria: só as parecidas que não foram pedidas", [x["id"] for x in tool("mudar_categoria", ids=["t1"], categoria="Lazer")["parecidas"]] == ["t9"])
r = tool("definir_orcamentos", itens=[{"categoria": "alimentacao", "valor": "8.750,50"}, {"categoria": "Lazer", "valor": 0}])
ok("orçamento: sem acento, formato brasileiro, antes e depois", r["mudancas"][0] == {"categoria": "Alimentação", "antes": 100, "depois": 8750.5, "confirmado": True}, r)
n = len(did("/categories/budgets"))
r = tool("definir_orcamentos", itens=[{"categoria": "Lazer", "valor": 10}, {"categoria": "Nada", "valor": 1}])
ok("um item errado: nada é gravado", r["error"] == "Nada foi gravado." and "Nada" in r["problemas"] and len(did("/categories/budgets")) == n, r)
ok("valor inválido: nada é gravado", tool("definir_orcamentos", itens=[{"categoria": "Lazer", "valor": -1}])["code"] == "invalid" and len(did("/categories/budgets")) == n)

print("3) bancos")
ok("Open Finance", tool("instituicao_no_open_finance", nome="Banco Xis")["no_open_finance"] is False and tool("instituicao_no_open_finance", nome="nu")["no_open_finance"] and tool("instituicao_no_open_finance", nome="Itaú")["no_open_finance"])
r = tool("atualizar_dados_bancos")
ok("padrão: só saldos, com o recusado em horário de Brasília", did("/financial-data/sync")[-1][2] == {"taskActions": ["account-balance"]}
   and r["iniciados"] == ["Nubank"] and r["recusados"][0]["pode_de_novo_em"] == "29/12/2026 22:30", r)
tool("atualizar_dados_bancos", bancos=["itau"])
ok("nome exato não pega o parecido", did("/financial-data/sync")[-1][2]["consentExternalIds"] == [ITAU])
posts = lambda: len([c for c in did("/financial-data/sync") if c[0] == "POST"])      # noqa: E731
n = posts()
ok("banco não conectado ou item errado: nada é pedido", "Inter" in tool("atualizar_dados_bancos", bancos=["Nubank", "Inter"])["error"]
   and tool("atualizar_dados_bancos", itens=["investimentos"])["code"] == "invalid" and posts() == n)
ANSWER["POST", "/financial-data/sync"] = 429, {"errorInfo": {"message": "Você pediu há pouco.", "nextAllowedAt": "2026-12-30T01:30:00Z"}}
r = tool("atualizar_dados_bancos")
ok("cota: motivo e horário", r == {"ok": False, "motivo": "Você pediu há pouco.", "pode_de_novo_em": "29/12/2026 22:30"}, r)
ANSWER["POST", "/financial-data/sync"] = "drop"
n = posts()
ok("sem resposta: manda conferir e não repete", "pode ter sido aceito" in tool("atualizar_dados_bancos")["error"] and posts() == n + 1)
r = tool("situacao_da_atualizacao")
ok("situação", r["total_bancos"] == 3 and r["bancos"][0]["limite"]["saldos"]["restam"] == 0 and r["contas"][0]["consultado_em"] == "29/12/2026 22:02", r)

print("4) Pix: registra, nunca paga")
sent = lambda: [c[2] for c in did("/payments/transfers")]      # noqa: E731
pay = lambda **k: tool("preparar_transferencia", origem="o1", **k)      # noqa: E731
for name, code, k in (("sem destino", "destination", {"valor": 10}), ("dois destinos", "destination", {"valor": 10, "chave_pix": "a@b.com", "conta_destino": "x"}),
                      ("sem valor", "amount", {"chave_pix": "a@b.com"}), ("valor zero", "amount", {"chave_pix": "a@b.com", "valor": 0}),
                      ("negativo", "amount", {"chave_pix": "a@b.com", "valor": -5}), ("chave inválida", "pix_key", {"chave_pix": "11111111111", "valor": 10}),
                      ("dados incompletos", "missing", {"valor": 10, "dados_bancarios": {"name": "X"}}),
                      ("biometria em conta própria", "biometrics", {"valor": 10, "conta_destino": "x", "biometria": True}),
                      ("acima do teto que a pessoa já tinha", "ceiling", {"chave_pix": "a@b.com", "valor": 500.01})):
    r = pay(**k)
    ok(name + ": recusa", r.get("code") == code, r)
ok("nenhuma recusa chegou à conta", sent() == [])
r = pay(chave_pix="111.444.777-35", valor=62.9)
ok("por biometria: link, e não pago", r["registrada"] and r["pago"] is False and r["modo"] == "pix_por_biometria" and "Nunca diga" in r["aviso"]
   and sent()[-1]["jsr"] is True and sent()[-1]["returnUrl"].startswith("https://granasmart.com.br"), r)
pix = importlib.import_module(app.plugin.__name__ + ".pix") if hasattr(app.plugin, "__name__") else next(m for n, m in list(sys.modules.items()) if n.endswith(".pix") and hasattr(m, "WATCHING"))
job = pix.WATCHING.jobs().get("t1", {})
ok("acompanha o Pix aqui, sem guardar chave nem link", "avisar sozinho" in r["acompanhamento"] and job.get("amount") == 62.9
   and "111444777" not in json.dumps(job).replace(".", "").replace("-", "") and "http" not in json.dumps(job), job)
ok("biometria=false e conta própria: link do banco", pay(chave_pix="a@b.com", valor=1, biometria=False)["modo"] == pay(conta_destino="c2", valor=1)["modo"] == "link_do_banco"
   and "jsr" not in sent()[-1] and "jsr" not in sent()[-2])
ok("copia e cola sem valor", "valor_obs" in pay(copia_e_cola=" 000201 ") and sent()[-1]["destinationQrCode"] == "000201" and "amount" not in sent()[-1])
ok("dados bancários", pay(valor=10, dados_bancarios={"name": "Loja", "taxId": "1", "ispb": "1", "branchCode": "1", "number": "1"})["destino"] == "Loja")
n = len(sent())
ANSWER["POST", "/payments/transfers"] = "drop"
r = pay(chave_pix="a@b.com", valor=10)
ok("sem resposta: uma tentativa só, e manda conferir", len(sent()) == n + 1 and r["code"] == "unreachable" and "historico_de_pix" in r["error"], r)
ANSWER["POST", "/payments/transfers"] = 422, {"error": "JSR_UNAVAILABLE"}
n = len(sent())
ok("biometria não liberada: tenta o link comum uma vez", pay(chave_pix="a@b.com", valor=10)["code"] == "refused" and [("jsr" in b) for b in sent()[n:]] == [True, False])
del ANSWER["POST", "/payments/transfers"]
P = app.plugin.pix
ok("o dia soma só o que foi registrado", P.day_total() == 74.9, P.day_total())
pay(chave_pix="a@b.com", valor=500)
ok("teto do dia", pay(chave_pix="a@b.com", valor=430)["code"] == "ceiling" and pay(chave_pix="a@b.com", valor=425)["registrada"])
(P.DIR / "limites.json").write_text("{quebrado")
n = len(sent())
ok("teto ilegível: não registra", pay(chave_pix="a@b.com", valor=1)["code"] == "unreadable" and len(sent()) == n)
log = (P.DIR / "registro.jsonl").read_text("utf-8")
ok("registro sem chave nem link", "preparada" in log and "falha" in log and "a@b.com" not in log and "http" not in log)
ok("situação pelo histórico", tool("status_do_pagamento", id_transferencia="t0")["situacao"] == "pago" and tool("status_do_pagamento", id_transferencia="t2")["situacao"] == "aguardando"
   and tool("status_do_pagamento", id_transferencia="zz")["code"] == "not_found")
for k, t in (("111.444.777-35", "cpf"), ("11222333000181", "cnpj"), ("21988887777", "phone"), ("6b0833a5894c4caf8301609f6b0833a5", "random")):
    ok("chave " + t, tool("validar_chave_pix", chave=k)["tipo_provavel"] == t)
ok("comprovante: id não vira outro caminho", tool("reenviar_comprovante", id_transferencia="../x")["error_type"] == "invalid_arguments" and "path" in tool("reenviar_comprovante", id_transferencia="t1"))
ok("nunca chama as rotas que pagam", not any(c[1] in ("/payments/jsr-pay", "/payments/instant-pix") for c in CALLS))
ok("aviso ao remover", "Pix" in app.service("grana.leave_warning")["text"])
print("5) Pix: aviso quando o banco termina")
pix.WATCHING.stop("t1")
ANSWER.pop(("POST", "/payments/transfers"), None)
HIST = "GET", "/payments/transfers/history"
look = lambda j, out: pix._look(j, out.append)      # noqa: E731
j = {"id": "t1", "amount": 10, "receiver": "", "started": time.time()}
for status, text in (("PENDING", None), ("PROCESSING", None), ("COMPLETED", "✅ Pix confirmado: o banco concluiu o pagamento de R$ 1.234,50 para Loja X."),
                     ("FAILED", "❌ O Pix de R$ 1.234,50 para Loja X não foi concluído pelo banco, então nada saiu da sua conta.")):
    ANSWER[HIST] = 200, {"recentTransfers": [{"transferId": "outro", "status": "COMPLETED"}, {"transferId": "t1", "status": status, "amount": 1234.5, "receiverName": "LOJA X"}]}
    out = []
    wait = look(j, out)
    ok(f"{status}: " + ("avisa e encerra" if text else "espera, sem avisar"), (wait is None and out[0].startswith(text)) if text else (wait == 20 and not out), (wait, out))
ok("sem valor nem nome a frase sai inteira", pix._ended({"status": "COMPLETED"}, {}) == "✅ Pix confirmado: o banco concluiu o pagamento.")
ANSWER[HIST] = 200, {"recentTransfers": []}
out = []
ok("Pix de outra transferência não avisa, e depois de 30 min olha mais devagar", look({**j, "started": time.time() - pix.AWAKE - 1}, out) == 60 and not out)
n = len(sent())
ANSWER[HIST] = "drop"
pix.WATCHING.RETRY = .05
pix.WATCHING.start("t1", id="t1", amount=10, receiver="Ana", cid="c1")
time.sleep(.3)
ok("conta fora do ar: continua acompanhando, sem avisar", "t1" in pix.WATCHING.jobs() and not app.said)
ANSWER[HIST] = 200, {"recentTransfers": [{"transferId": "t1", "status": "COMPLETED", "amount": 10, "receiverName": "Ana"}]}
pix.WATCHING.wake()
time.sleep(.5)
ok("avisa uma vez, na conversa que preparou", len(app.said) == 1 and app.said[0]["cid"] == "c1" and app.said[0]["notify"] is False and "Ana" in app.said[0]["text"]
   and not pix.WATCHING.jobs(), app.said)
pix._watch("t3", 5, "")
time.sleep(.3)
pix.WATCHING.stop("t3")
pix._tell("x")
ok("fora da conversa do app, avisa pelo canal da pessoa", app.said[-1]["notify"] is True and app.said[-1]["cid"] == "")
ok("acompanhar nunca registra um Pix", len(sent()) == n)

app.end()
