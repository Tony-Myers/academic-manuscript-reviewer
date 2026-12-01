"""Requested versus resolved review settings. No inference, persistence or prompt changes."""
from pathlib import Path


def model_profile(model):
    name = Path(str(model or '')).name.lower()
    qwen = 'qwen' in name
    gemma = 'gemma' in name
    return {'family': 'qwen' if qwen else ('gemma' if gemma else 'unconfirmed'),
            'reasoning_controls': qwen,
            # Whether the chat template honours enable_thinking=false. Gemma 4's
            # canonical template uses that variable, and llama-server otherwise
            # turns thinking on for it; reasoning effort and Qwen sampling remain Qwen-only.
            'thinking_switch': qwen or gemma,
            'sampling': 'application profile' if qwen else 'server/template defaults',
            'compatibility': 'unconfirmed until loaded'}


def resolve(*, pathway='current', thinking='1', vision='', numerical_checks='0', development_mode='0',
            default_vision=False, effort='medium', model='', capability=None, template_controls=True):
    if pathway not in ('current', 'integrated'):
        raise ValueError('Unknown review method')
    profile = model_profile(model)
    controls = profile['reasoning_controls'] and template_controls
    vision_enabled = default_vision if vision == '' else str(vision).lower() in ('1', 'true', 'on')
    thinking = str(thinking)
    requested = 'Medium requested' if pathway == 'integrated' else ('Disabled where supported' if thinking == '0' else ('Synthesis only; ' if thinking == 'synthesis' else '') + str(effort or 'template default') + ' requested')
    notes = []
    if not controls:
        requested = 'Model/template default; application reasoning controls unavailable'
        notes.append('Reasoning control compatibility has not been established for this model.')
    elif thinking != '0' or pathway == 'integrated':
        notes.append('Requested effort is not proof of emitted reasoning; actual request/recovery records are saved after processing.')
    if vision_enabled:
        notes.append('Selected-page visual processing may add model requests. Capability does not mean any page has been examined.')
    return {'pathway': pathway,
            'method': 'Integrated review — Whole-manuscript' if pathway == 'integrated' else 'Established review — Multi-stage',
            'model': Path(str(model)).name or 'Identity not reported',
            'reasoning': requested, 'reasoning_controls_available': controls,
            'vision_enabled': vision_enabled, 'vision_capability': capability if capability is not None else 'unconfirmed',
            'vision_capability_description': ('server reports image-input support; page examination is recorded per review' if capability is True else 'server reports image input unavailable' if capability is False else 'image-input capability unconfirmed'),
            'numerical_checks': pathway == 'integrated' and str(numerical_checks) == '1',
            'numerical_explanation': 'Selective deterministic checks of supported analyses; no additional model calls.' if pathway == 'integrated' else 'Established-pathway numerical checks; integrated option does not apply.',
            'development_mode': str(development_mode) == '1',
            'sampling': profile['sampling'], 'notes': notes,
            'can_start': pathway != 'integrated' or controls}
