"""Time first visible text and decode throughput, independent of SSE framing."""
import re


# Numeric probes are mostly 1–3 digit groups and separators. Count complete
# text, not transport packets: even one number can arrive in several deltas.
_PIECE = re.compile(r'\d{1,3}|[A-Za-z]{1,4}|\s+|.')


def _visible_tokens(usage, thinking):
    if not isinstance(usage, dict):
        return None
    field = 'output_tokens' if 'output_tokens' in usage else 'completion_tokens'
    total = usage.get(field)
    details = usage.get(field + '_details') or {}
    if not isinstance(details, dict):
        return None
    hidden = details.get('reasoning_tokens', usage.get('reasoning_tokens', None if thinking else 0))
    if type(total) is int and type(hidden) is int and 0 <= hidden < total <= 8192:
        return total - hidden
    return None


class StreamMetrics:
    def __init__(self, start, notify):
        self.start = start
        self.notify = notify
        self.first = self.last = self.sent = None
        self.first_text = ''
        self.first_count = 0
        self.thinking = False

    def observe(self, chunks, received):
        if not chunks[-1].strip():
            return
        if self.first is None:
            self.first = received
            self.first_text = chunks[-1].lstrip()
            self.first_count = sum(1 for _ in _PIECE.finditer(self.first_text))
        self.last = received
        if self.notify and (self.sent is None or received - self.sent >= .25):
            self.sent = received
            self.notify(self.measure(chunks))

    def measure(self, chunks, usage=None):
        span = self.last - self.first
        rate = None
        estimated = False
        # A buffered response with no meaningful decode interval is not a
        # throughput sample. The entire first chunk is already present at
        # t_first; usage only counts the full answer, never its packet split.
        if span >= .05:
            text = ''.join(chunks).strip()
            if text.startswith(self.first_text) and len(text) > len(self.first_text):
                tokens = _visible_tokens(usage, self.thinking) if self.first_count == 1 else None
                # Estimate both sides with the same tokenizer rather than
                # subtracting an approximate chunk from an exact usage total.
                if tokens is None:
                    tokens = sum(1 for _ in _PIECE.finditer(text))
                    estimated = tokens > self.first_count
                if tokens > self.first_count:
                    rate = round((tokens - self.first_count) / span, 3)
        return {'ttft_ms': round((self.first - self.start) * 1000, 2),
                'tokens_per_second': rate, 'estimated': estimated}
