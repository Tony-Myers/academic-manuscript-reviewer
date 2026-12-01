"""Summary-statistic procedures, independent of extraction and manuscript domain.

SciPy supplies distribution tails; absence is explicit, never approximated by a
normal distribution. Adding a procedure requires an explicit registry entry.
"""
import math


class CalculationUnavailable(RuntimeError):
    pass


def _distribution():
    try:
        from scipy.stats import t
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        raise CalculationUnavailable('SciPy is unavailable or incompatible; no p-value calculated.') from exc
    return t


def _number(value, name):
    if isinstance(value, bool):
        raise ValueError(name + ' must be a finite number')
    try:
        value = float(value.replace('−','-') if isinstance(value,str) else value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(name + ' must be a finite number') from exc
    if not math.isfinite(value):
        raise ValueError(name + ' must be a finite number')
    return value


def independent_t(mean1, sd1, n1, mean2, sd2, n2, *, equal_var=False):
    """Two-sided independent t calculation. This does not identify the right test.

    SD means corrected sample SD, not SE. Independence, distributional adequacy
    and equal variances (Student only) remain caller assumptions.
    """
    m1, m2 = _number(mean1, 'mean1'), _number(mean2, 'mean2')
    s1, s2 = _number(sd1, 'sd1'), _number(sd2, 'sd2')
    a, b = _number(n1, 'n1'), _number(n2, 'n2')
    if min(s1, s2) < 0:
        raise ValueError('Sample SD cannot be negative')
    if min(a, b) < 2 or not a.is_integer() or not b.is_integer():
        raise ValueError('Each sample requires an integer n >= 2')
    if equal_var:
        df = a + b - 2
        pooled = math.hypot(s1 * math.sqrt((a-1)/df), s2 * math.sqrt((b-1)/df))
        se = pooled * math.hypot(1/math.sqrt(a), 1/math.sqrt(b))
    else:
        x, y = s1/math.sqrt(a), s2/math.sqrt(b)
        se = math.hypot(x, y)
        if se == 0:
            raise ValueError('Both variances are zero; t-test is undefined')
        df = 1 / ((x/se)**4/(a-1) + (y/se)**4/(b-1))
    difference = m1 - m2
    if not se or not all(math.isfinite(v) for v in (se, df, difference)):
        raise ValueError('Degenerate or non-finite calculation')
    statistic = difference/se
    if not math.isfinite(statistic):
        raise ValueError('Statistic exceeds the numerical range')
    dist = _distribution()
    pvalue = float(2 * dist.sf(abs(statistic), df))
    logp = float(math.log(2) + dist.logsf(abs(statistic), df))
    return {'mean_difference': difference, 'standard_error': se, 't': statistic,
            'degrees_of_freedom': df, 'p_value': pvalue,
            'log_p_value': logp if math.isfinite(logp) else None,
            'underflow': pvalue == 0,
            'alternative': 'two-sided', 'distribution': 'scipy.stats.t.sf',
            'equal_variances_assumed': bool(equal_var)}


PROCEDURES = {
    'welch': {'label': 'independent-groups Welch t-test',
              'calculate': lambda *args: independent_t(*args, equal_var=False)},
    'student': {'label': 'independent-groups Student t-test',
                'calculate': lambda *args: independent_t(*args, equal_var=True)},
}
