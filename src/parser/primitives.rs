use winnow::ascii::{float, space1};
use winnow::combinator::{alt, repeat};
use winnow::token::{literal, take_till};
use winnow::Parser;
use winnow::Result;

/// Parses padding: either an inline `$` comment running to the end of the line,
/// or a run of whitespace. Returns the consumed text.
fn padding<'s>(input: &mut &'s str) -> Result<&'s str> {
    alt(((literal("$"), take_till(0.., |c| c == '\n' )).take(), space1)).parse_next(input)
}

fn number_phrase<'s>(input: &mut &'s str) -> Result<&'s str> {
    (float::<_, f64, _>, repeat::<_, _, Vec<&str>, _, _>(0.., padding)).take().parse_next(input)
}

#[cfg(test)]
mod test {
    use super::*;

    #[test]
    fn test_padding() {
        assert_eq!(padding.parse_next(&mut "$ hi this\n"), Ok("$ hi this"));
        assert_eq!(padding.parse_next(&mut "$ hi this"), Ok("$ hi this"));
        assert_eq!(padding.parse_next(&mut "    "), Ok("    "));
        assert_eq!(padding.parse_next(&mut "    123"), Ok("    "));
        assert!(padding.parse_next(&mut "124  ").is_err());
    }

    #[test]
    fn test_number() {
        assert_eq!(number_phrase.parse_next(&mut "1.23"), Ok("1.23"));
        assert_eq!(number_phrase.parse_next(&mut "1.23 $ hi this\n"), Ok("1.23 $ hi this"));
        assert_eq!(number_phrase.parse_next(&mut "6.02e23"), Ok("6.02e23"));
        assert_eq!(number_phrase.parse_next(&mut "-6.02e+23 $hi"), Ok("-6.02e+23 $hi"));
        assert!(padding.parse_next(&mut "foo").is_err());

    }

}
