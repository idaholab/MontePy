//! Turns numbers into MCNP text.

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
