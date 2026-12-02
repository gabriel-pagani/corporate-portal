import json
import logging

# Desligado por padrão (o projeto não configura LOGGING): a API não grava nada disso.
# O comando update_customers_vendors liga o DEBUG e grava um arquivo por CNPJ.
logger = logging.getLogger('app.customer_vendor')


def log_step(title: str, value=None):
    """Registra uma etapa do cadastro. `value` pode ser uma função, chamada só com o log ligado."""
    if not logger.isEnabledFor(logging.DEBUG):
        return
    if callable(value):
        value = value()
    text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False, default=str)
    logger.debug('%s\n%s\n', title, text)


def _flatten(value, prefix=''):
    if not isinstance(value, dict):
        return {prefix.rstrip('.'): value}
    flat = {}
    for key, item in value.items():
        flat.update(_flatten(item, f'{prefix}{key}.'))
    return flat


def changes(before: dict, after: dict) -> str:
    """Campo a campo, o que muda de `before` para `after` (`None` é campo que sai do registro)."""
    old, new = _flatten(before), _flatten(after)
    lines = [f'{key}: {old.get(key)!r} -> {new.get(key)!r}' for key in sorted(old.keys() | new.keys())
             if old.get(key) != new.get(key)]
    return '\n'.join(lines) or 'Nada muda.'
