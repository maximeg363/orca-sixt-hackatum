"""Buchungs-Chats: ein Case pro Auswärtstermin.

Jeder Case hat sofort einen Buchungsvorschlag (trips.plan + SIXT-Angebote), einen Chat mit Widgets,
der die Buchung anpasst, einen Checkout und die Freigabe durch den Chef.
Baut auf sixt.call und trips.* auf. State im Speicher: Neustart = Demo-Reset.

Agent: mit ANTHROPIC_API_KEY antwortet Claude über die Anthropic API und ruft Tools auf,
sonst mit LLM_GW_API_KEY ein Modell über den SIXT-Gateway.
Ohne Key oder bei Fehlern übernimmt ein regelbasierter Agent mit denselben Tools (Plan B für die Bühne).
"""

# Paket statt einer 5000-Zeilen-Datei. Wo was liegt: ARCHITECTURE.md.
# Alle Namen der Module (auch _private) stehen wie früher unter cases.X bereit, damit app.py, routes/ und engine.py
# nichts umstellen müssen. Reihenfolge = Abhängigkeit beim Import (Register und Konfiguration zuerst).
from importlib import import_module as _imp

_MODULES = ['config', 'state', 'tool_schema', 'live', 'util', 'offers', 'build', 'finish', 'tools', 'returns', 'chain', 'options', 'actions', 'agent', 'agent_rules', 'booking', 'demo_events', 'questions', 'adhoc', 'output', 'company', 'decision_stack', 'prefs', 'receipt', 'counter_check', 'llm']

for _name in _MODULES:
    _m = _imp(f".{_name}", __name__)
    globals().update({k: v for k, v in vars(_m).items() if not k.startswith("__")})
del _name, _m, _imp

# Zusatz-Tools (TOOLS.append in prefs, counter_check, llm) in fester Reihenfolge wie früher, egal welches Modul
# über die Querverweise zuerst geladen wurde: Basis-Tools zuerst, dann nach Modulreihenfolge in _MODULES.
from .state import MORE_TOOLS  # noqa: E402
from .tool_schema import TOOLS  # noqa: E402

TOOLS.sort(key=lambda t: 0 if t["name"] not in MORE_TOOLS
           else 1 + _MODULES.index(getattr(MORE_TOOLS[t["name"]], "__module__", "").rsplit(".", 1)[-1]))
