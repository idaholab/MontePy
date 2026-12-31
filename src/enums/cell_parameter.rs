//! The parameters that may be given on a cell input.

use std::fmt;
use std::str::FromStr;

/// A cell parameter, without its modifier, number or particles.
///
/// TODO: only some of the keywords of MCNP are here. The manual also lists PWT, EXT,
/// FCL, WWN, DXC, NONU, PD, TRCL, ELPT, COSY, BFLCL and UNC.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum CellParameter {
    Imp,
    Vol,
    U,
    Lat,
    Fill,
    Tmp,
}

impl CellParameter {
    /// The keyword, in lower case.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Imp => "imp",
            Self::Vol => "vol",
            Self::U => "u",
            Self::Lat => "lat",
            Self::Fill => "fill",
            Self::Tmp => "tmp",
        }
    }
}

impl fmt::Display for CellParameter {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// A word that isn't a cell parameter.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UnknownCellParameter(pub String);

impl fmt::Display for UnknownCellParameter {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "unknown cell parameter: {}", self.0)
    }
}

impl std::error::Error for UnknownCellParameter {}

impl FromStr for CellParameter {
    type Err = UnknownCellParameter;

    /// Ignores case.
    fn from_str(word: &str) -> Result<Self, Self::Err> {
        match word.to_ascii_lowercase().as_str() {
            "imp" => Ok(Self::Imp),
            "vol" => Ok(Self::Vol),
            "u" => Ok(Self::U),
            "lat" => Ok(Self::Lat),
            "fill" => Ok(Self::Fill),
            "tmp" => Ok(Self::Tmp),
            _ => Err(UnknownCellParameter(word.to_string())),
        }
    }
}
