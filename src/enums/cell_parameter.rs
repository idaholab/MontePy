//! The parameters that may be given on a cell input.

use std::fmt;
use std::str::FromStr;

/// A cell parameter, without its modifier, number or particles. These are the
/// keywords of manual section 5.2.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum CellParameter {
    Imp,
    Vol,
    Pwt,
    Ext,
    Fcl,
    Wwn,
    Dxc,
    Nonu,
    Pd,
    Tmp,
    U,
    Trcl,
    Lat,
    Fill,
    Elpt,
    Cosy,
    Bflcl,
    Unc,
}

impl CellParameter {
    pub const ALL: [Self; 18] = [
        Self::Imp,
        Self::Vol,
        Self::Pwt,
        Self::Ext,
        Self::Fcl,
        Self::Wwn,
        Self::Dxc,
        Self::Nonu,
        Self::Pd,
        Self::Tmp,
        Self::U,
        Self::Trcl,
        Self::Lat,
        Self::Fill,
        Self::Elpt,
        Self::Cosy,
        Self::Bflcl,
        Self::Unc,
    ];

    /// The keyword, in lower case.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Imp => "imp",
            Self::Vol => "vol",
            Self::Pwt => "pwt",
            Self::Ext => "ext",
            Self::Fcl => "fcl",
            Self::Wwn => "wwn",
            Self::Dxc => "dxc",
            Self::Nonu => "nonu",
            Self::Pd => "pd",
            Self::Tmp => "tmp",
            Self::U => "u",
            Self::Trcl => "trcl",
            Self::Lat => "lat",
            Self::Fill => "fill",
            Self::Elpt => "elpt",
            Self::Cosy => "cosy",
            Self::Bflcl => "bflcl",
            Self::Unc => "unc",
        }
    }
}

/// A keyword of the list after `like n but`, which may also change the material and
/// density.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum LikeParameter {
    Mat,
    Rho,
    Cell(CellParameter),
}

impl LikeParameter {
    /// The keyword, in lower case.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Mat => "mat",
            Self::Rho => "rho",
            Self::Cell(parameter) => parameter.as_str(),
        }
    }
}

impl FromStr for LikeParameter {
    type Err = UnknownCellParameter;

    fn from_str(word: &str) -> Result<Self, Self::Err> {
        if word.eq_ignore_ascii_case("mat") {
            Ok(Self::Mat)
        } else if word.eq_ignore_ascii_case("rho") {
            Ok(Self::Rho)
        } else {
            word.parse().map(Self::Cell)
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
        Self::ALL
            .into_iter()
            .find(|parameter| word.eq_ignore_ascii_case(parameter.as_str()))
            .ok_or_else(|| UnknownCellParameter(word.to_string()))
    }
}
