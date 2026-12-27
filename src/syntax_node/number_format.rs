//! Turns numbers into MCNP text.

/// The most decimal places any `f64` can need.
const MAX_PRECISION: usize = 1100;

/// The same test as Python's `math.isclose`.
pub fn is_close(a: f64, b: f64, rel_tol: f64, abs_tol: f64) -> bool {
    a == b || (a - b).abs() <= (rel_tol * a.abs().max(b.abs())).max(abs_tol)
}

/// Reads a number, including Fortran's `6.02+23`, which leaves out the `e`.
pub fn parse_fortran(text: &str) -> Option<f64> {
    if let Ok(value) = text.parse() {
        return Some(value);
    }
    // the exponent's sign is the last one, and it follows a digit or a point
    let sign = text.rfind(['+', '-'])?;
    let significand = &text[..sign];
    if !significand.ends_with(|c: char| c.is_ascii_digit() || c == '.') {
        return None;
    }
    format!("{significand}e{}", &text[sign..]).parse().ok()
}

/// Whether `text` reads back as `value`.
fn reads_back(text: &str, value: f64, rel_tol: f64) -> bool {
    text.parse::<f64>()
        .is_ok_and(|parsed| is_close(parsed, value, rel_tol, 0.0))
}

/// Fixed-point digits with at least `min_precision` decimal places, and more if
/// `value` needs them. Returns the text and the decimal places used.
pub fn fixed(value: f64, min_precision: usize, rel_tol: f64) -> (String, usize) {
    let precision = (min_precision..MAX_PRECISION)
        .find(|&p| !value.is_finite() || reads_back(&format!("{value:.p$}"), value, rel_tol))
        .unwrap_or(MAX_PRECISION);
    (format!("{value:.precision$}"), precision)
}

/// The significand, exponent, and significand's decimal places of `value`, with at
/// least `min_precision` of them.
pub fn scientific(value: f64, min_precision: usize, rel_tol: f64) -> (String, i32, usize) {
    // 17 significant digits round-trip any `f64`
    let precision = (min_precision..17)
        .find(|&p| reads_back(&format!("{value:.p$e}"), value, rel_tol))
        .unwrap_or(min_precision.max(16));
    let text = format!("{value:.precision$e}");
    let (significand, exponent) = text.split_once('e').unwrap_or((text.as_str(), "0"));
    (
        significand.to_string(),
        exponent.parse().unwrap_or(0),
        precision,
    )
}

/// The shortest text for a number with no original formatting to follow.
pub fn general(value: f64, rel_tol: f64) -> String {
    if !value.is_finite() {
        return value.to_string();
    }
    let (significand, exponent, _) = scientific(value, 0, rel_tol);
    // the same switch to scientific notation as Python's `g` format
    if !(-4..16).contains(&exponent) {
        let sign = if exponent < 0 { '-' } else { '+' };
        return format!("{significand}e{sign}{:02}", exponent.unsigned_abs());
    }
    let digits = significand.chars().filter(char::is_ascii_digit).count() as i32;
    let decimals = (digits - 1 - exponent).max(0) as usize;
    format!("{value:.decimals$}")
}

/// Puts `prefix` before `digits`, with zeros between them to reach `width`.
///
/// `length` is how long `digits` counts as being.
pub fn zero_fill(prefix: &str, digits: &str, length: usize, width: usize) -> String {
    let zeros = width.saturating_sub(prefix.len() + length);
    format!("{prefix}{}{digits}", "0".repeat(zeros))
}

#[cfg(test)]
mod test {
    use super::*;

    #[test]
    fn parses_fortran_floats() {
        assert_eq!(parse_fortran("6.02+23"), Some(6.02e23));
        assert_eq!(parse_fortran("-1.602-19"), Some(-1.602e-19));
        assert_eq!(parse_fortran("1.0e-2"), Some(0.01));
        assert_eq!(parse_fortran("-5"), Some(-5.0));
        for bad in ["abc", "1.0+", "--1", "1e+-2", ""] {
            assert_eq!(parse_fortran(bad), None, "{bad}");
        }
    }
}
