# Minhas finanças, a Grana Bot app

The person's Grana Smart account: the bot's tools (spending, categories, budgets, investments, banks, Pix) and the screens Início,
Transações and Categorias.

- `core.py`: the account API. Address and access come from Grana Bot; nothing is written here.
- `money.py`, `banks.py`, `pix.py`: the tools. Pix is only registered: the owner authorizes it at the bank, with biometrics.
- `grana_app/`: the pages. They read and change the account through this plugin, on the person's machine (`pages.py`). The last answer is kept in `exportar/apps/grana-smart/`, to show while the machine wakes up.

Tests: `app conferir`, from [grana-bot-sdk](https://github.com/grana-capital/grana-bot-sdk).
