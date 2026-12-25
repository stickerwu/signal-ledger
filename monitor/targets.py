"""Conservative defaults for explicitly added catalog routes."""
import unicodedata
from .protocols import supported_effort


def normalized_name(value):
    return ''.join(c for c in unicodedata.normalize('NFKC',value).casefold() if c.isalnum())


def initial_options(model,scorers):
    name=model['model']
    for source,scorer in scorers.items():
        aliases=getattr(scorer,'aliases',{})
        if aliases.get(name,name) in scorer.candidates:
            return {'fingerprint_source':source,'expected_model':name,
                'effort':supported_effort('xhigh',model.get('efforts',[])) or 'xhigh'}
    for source,scorer in scorers.items():
        labels=getattr(scorer,'model_labels',{});matches=set()
        for candidate in scorer.candidates:
            if normalized_name(name) in (normalized_name(candidate),normalized_name(labels.get(candidate,candidate))):
                matches.add(candidate)
        if len(matches)==1:
            return {'fingerprint_source':source,'expected_model':matches.pop(),
                'effort':supported_effort('xhigh',model.get('efforts',[])) or 'xhigh'}
    return {'fingerprint_source':'lm-detector' if 'lm-detector' in scorers else 'modeltrace',
        'expected_model':name,'effort':supported_effort('xhigh',model.get('efforts',[])) or 'xhigh'}
