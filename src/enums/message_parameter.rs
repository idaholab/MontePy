//! The entries that may be given in a message block.

use std::fmt;
use std::str::FromStr;

/// An entry of a message block: a file name, which is given as `keyword=value`, or an
/// option, which may be given a value after a space.
///
/// These are the keywords of manual sections 3.3.2.1 and 3.3.2.2, Tables 3.4 and 3.6.
/// The mode options (`i`, `r`, and so on) and `DEV-TEST` are not included yet.
/// `DUMN1` and `DUMN2` are not included either, as they have digits in their names.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum MessageParameter {
    // file names, Table 3.4
    Com,
    ComOut,
    Histp,
    Inp,
    Ksental,
    Linkin,
    Linkout,
    Mctal,
    Mdata,
    Meshtal,
    Name,
    Outp,
    Partinp,
    Plotm,
    Ptrac,
    Rssa,
    Runtpe,
    Srctp,
    Wssa,
    Wwinp,
    Wwone,
    Wwout,
    Xsdir,
    // options, Table 3.6
    Balance,
    /// `CN m`, which continues a run from the dump `m`.
    Cn,
    /// `C m`, which continues a run from dump `m`, or the last dump if `m` is omitted.
    C,
    Dbug,
    Eol,
    Fatal,
    Notek,
    Print,
    Tasks,
}

impl MessageParameter {
    /// Every entry, in the order of the manual's tables.
    pub const ALL: [Self; 32] = [
        Self::Com,
        Self::ComOut,
        Self::Histp,
        Self::Inp,
        Self::Ksental,
        Self::Linkin,
        Self::Linkout,
        Self::Mctal,
        Self::Mdata,
        Self::Meshtal,
        Self::Name,
        Self::Outp,
        Self::Partinp,
        Self::Plotm,
        Self::Ptrac,
        Self::Rssa,
        Self::Runtpe,
        Self::Srctp,
        Self::Wssa,
        Self::Wwinp,
        Self::Wwone,
        Self::Wwout,
        Self::Xsdir,
        Self::Balance,
        Self::Cn,
        Self::C,
        Self::Dbug,
        Self::Eol,
        Self::Fatal,
        Self::Notek,
        Self::Print,
        Self::Tasks,
    ];

    /// The file names, which may be abbreviated to a unique prefix.
    const FILES: [Self; 23] = [
        Self::Com,
        Self::ComOut,
        Self::Histp,
        Self::Inp,
        Self::Ksental,
        Self::Linkin,
        Self::Linkout,
        Self::Mctal,
        Self::Mdata,
        Self::Meshtal,
        Self::Name,
        Self::Outp,
        Self::Partinp,
        Self::Plotm,
        Self::Ptrac,
        Self::Rssa,
        Self::Runtpe,
        Self::Srctp,
        Self::Wssa,
        Self::Wwinp,
        Self::Wwone,
        Self::Wwout,
        Self::Xsdir,
    ];

    /// The keyword, in lower case.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Com => "com",
            Self::ComOut => "comout",
            Self::Histp => "histp",
            Self::Inp => "inp",
            Self::Ksental => "ksental",
            Self::Linkin => "linkin",
            Self::Linkout => "linkout",
            Self::Mctal => "mctal",
            Self::Mdata => "mdata",
            Self::Meshtal => "meshtal",
            Self::Name => "name",
            Self::Outp => "outp",
            Self::Partinp => "partinp",
            Self::Plotm => "plotm",
            Self::Ptrac => "ptrac",
            Self::Rssa => "rssa",
            Self::Runtpe => "runtpe",
            Self::Srctp => "srctp",
            Self::Wssa => "wssa",
            Self::Wwinp => "wwinp",
            Self::Wwone => "wwone",
            Self::Wwout => "wwout",
            Self::Xsdir => "xsdir",
            Self::Balance => "balance",
            Self::Cn => "cn",
            Self::C => "c",
            Self::Dbug => "dbug",
            Self::Eol => "eol",
            Self::Fatal => "fatal",
            Self::Notek => "notek",
            Self::Print => "print",
            Self::Tasks => "tasks",
        }
    }
}

impl fmt::Display for MessageParameter {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// A word that isn't an entry of a message block, or that is an ambiguous prefix of
/// one.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UnknownMessageParameter(pub String);

impl fmt::Display for UnknownMessageParameter {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "unknown message block entry: {}", self.0)
    }
}

impl std::error::Error for UnknownMessageParameter {}

impl FromStr for MessageParameter {
    type Err = UnknownMessageParameter;

    /// Ignores case. A whole name always matches. A file name may also be given as a
    /// prefix, as long as only one file name starts with it. `r` alone is `runtpe`, as
    /// in the manual's `r= sphere.r`, even though `rssa` also starts with `r`.
    fn from_str(word: &str) -> Result<Self, Self::Err> {
        let lower = word.to_ascii_lowercase();
        if let Some(exact) = Self::ALL.into_iter().find(|name| name.as_str() == lower) {
            return Ok(exact);
        }
        if lower == "r" {
            return Ok(Self::Runtpe);
        }
        let mut prefixed = Self::FILES
            .into_iter()
            .filter(|name| !lower.is_empty() && name.as_str().starts_with(&lower));
        match (prefixed.next(), prefixed.next()) {
            (Some(name), None) => Ok(name),
            _ => Err(UnknownMessageParameter(word.to_string())),
        }
    }
}
