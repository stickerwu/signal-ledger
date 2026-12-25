import math

THRESHOLD = .90
MAX_PARALLEL_TARGETS = 8
BANK_NAMES = {'modeltrace':'ModelTrace','lm-detector':'LM Detector'}
SIGNAL_LABELS = {
    'consistent': '与预期一致', 'mismatch': '疑似不一致',
    'unlisted': '模型未收录', 'uncertain': '结果不确定',
    'insufficient': '有效样本不足', 'failed': '探测失败',
    'pending': '尚未检测', 'stale': '结果已过期', 'interrupted': '检测已中断',
}

def calibrated_probability(value):
    return type(value) in (float,int) and math.isfinite(value) and 0<=value<=1


def reliable_prediction(score):
    probability=score.get('probability')
    return (score.get('used_outputs',0)>=3 and bool(score.get('prediction'))
        and score.get('decision') not in ('reject','not_model')
        and calibrated_probability(probability) and probability>=THRESHOLD)

def classify(score, expected_model, candidates):
    if not score or score.get('used_outputs',0) < 3:
        return 'insufficient'
    expected_model=(score.get('bank_aliases') or {}).get(expected_model,expected_model)
    if expected_model not in candidates:
        return 'unlisted'
    if not reliable_prediction(score):
        return 'uncertain'
    return 'consistent' if score.get('prediction') == expected_model else 'mismatch'
