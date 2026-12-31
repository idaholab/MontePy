//! The surface types of MCNP.

use std::fmt;
use std::str::FromStr;

/// The surface types. The names match `SurfaceType` in
/// `montepy/surfaces/surface_type.py`.
///
/// Parsing ignores case, and `Display` writes the MCNP mnemonic in upper case.
#[allow(non_camel_case_types, clippy::upper_case_acronyms)]
#[derive(Clone, Copy, Debug, serde::Deserialize, PartialEq, Eq, Hash, serde::Serialize)]
pub enum SurfaceType {
    // planes
    P,
    PX,
    PY,
    PZ,
    // spheres
    SO,
    S,
    SX,
    SY,
    SZ,
    // cylinders
    C_X,
    C_Y,
    C_Z,
    CX,
    CY,
    CZ,
    // cones
    K_X,
    K_Y,
    K_Z,
    KX,
    KY,
    KZ,
    // generalized 3D conics
    SQ,
    GQ,
    // tori
    TX,
    TY,
    TZ,
    // by points
    X,
    Y,
    Z,
    // macrobodies
    BOX,
    RPP,
    SPH,
    RCC,
    RHP,
    HEX,
    REC,
    TRC,
    ELL,
    WED,
    ARB,
}

impl SurfaceType {
    /// The MCNP mnemonic, in upper case.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::P => "P",
            Self::PX => "PX",
            Self::PY => "PY",
            Self::PZ => "PZ",
            Self::SO => "SO",
            Self::S => "S",
            Self::SX => "SX",
            Self::SY => "SY",
            Self::SZ => "SZ",
            Self::C_X => "C/X",
            Self::C_Y => "C/Y",
            Self::C_Z => "C/Z",
            Self::CX => "CX",
            Self::CY => "CY",
            Self::CZ => "CZ",
            Self::K_X => "K/X",
            Self::K_Y => "K/Y",
            Self::K_Z => "K/Z",
            Self::KX => "KX",
            Self::KY => "KY",
            Self::KZ => "KZ",
            Self::SQ => "SQ",
            Self::GQ => "GQ",
            Self::TX => "TX",
            Self::TY => "TY",
            Self::TZ => "TZ",
            Self::X => "X",
            Self::Y => "Y",
            Self::Z => "Z",
            Self::BOX => "BOX",
            Self::RPP => "RPP",
            Self::SPH => "SPH",
            Self::RCC => "RCC",
            Self::RHP => "RHP",
            Self::HEX => "HEX",
            Self::REC => "REC",
            Self::TRC => "TRC",
            Self::ELL => "ELL",
            Self::WED => "WED",
            Self::ARB => "ARB",
        }
    }
}

impl fmt::Display for SurfaceType {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.pad(self.as_str())
    }
}

/// A word that isn't a surface type.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UnknownSurfaceType(pub String);

impl fmt::Display for UnknownSurfaceType {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "unknown surface type: {:?}", self.0)
    }
}

impl std::error::Error for UnknownSurfaceType {}

impl FromStr for SurfaceType {
    type Err = UnknownSurfaceType;

    fn from_str(word: &str) -> Result<Self, Self::Err> {
        Ok(match word.to_ascii_uppercase().as_str() {
            "P" => Self::P,
            "PX" => Self::PX,
            "PY" => Self::PY,
            "PZ" => Self::PZ,
            "SO" => Self::SO,
            "S" => Self::S,
            "SX" => Self::SX,
            "SY" => Self::SY,
            "SZ" => Self::SZ,
            "C/X" => Self::C_X,
            "C/Y" => Self::C_Y,
            "C/Z" => Self::C_Z,
            "CX" => Self::CX,
            "CY" => Self::CY,
            "CZ" => Self::CZ,
            "K/X" => Self::K_X,
            "K/Y" => Self::K_Y,
            "K/Z" => Self::K_Z,
            "KX" => Self::KX,
            "KY" => Self::KY,
            "KZ" => Self::KZ,
            "SQ" => Self::SQ,
            "GQ" => Self::GQ,
            "TX" => Self::TX,
            "TY" => Self::TY,
            "TZ" => Self::TZ,
            "X" => Self::X,
            "Y" => Self::Y,
            "Z" => Self::Z,
            "BOX" => Self::BOX,
            "RPP" => Self::RPP,
            "SPH" => Self::SPH,
            "RCC" => Self::RCC,
            "RHP" => Self::RHP,
            "HEX" => Self::HEX,
            "REC" => Self::REC,
            "TRC" => Self::TRC,
            "ELL" => Self::ELL,
            "WED" => Self::WED,
            "ARB" => Self::ARB,
            _ => return Err(UnknownSurfaceType(word.to_string())),
        })
    }
}

#[cfg(test)]
mod test {
    use super::*;

    /// Every mnemonic, in the order of the Python enum.
    const MNEMONICS: &str = "P PX PY PZ SO S SX SY SZ C/X C/Y C/Z CX CY CZ K/X K/Y K/Z \
        KX KY KZ SQ GQ TX TY TZ X Y Z BOX RPP SPH RCC RHP HEX REC TRC ELL WED ARB";

    #[test]
    fn test_surface_type_round_trips() {
        for word in MNEMONICS.split_whitespace() {
            for text in [word.to_string(), word.to_ascii_lowercase()] {
                let surface: SurfaceType = text.parse().unwrap();
                assert_eq!(surface.to_string(), word);
            }
        }
    }

    #[test]
    fn test_surface_type_unknown() {
        for bad in ["", "Q", "PXX", "C_X", " PX"] {
            assert_eq!(
                bad.parse::<SurfaceType>(),
                Err(UnknownSurfaceType(bad.to_string()))
            );
        }
    }
}
