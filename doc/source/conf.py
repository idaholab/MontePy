# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

# -- Path setup --------------------------------------------------------------

# If extensions (or modules to document with autodoc) are in another directory,
# add these directories to sys.path here. If the directory is relative to the
# documentation root, use os.path.abspath to make it absolute, like shown here.
#
import importlib.metadata
import os
import sys
from sphinx import addnodes

sys.path.insert(0, os.path.abspath("../.."))
sys.path.insert(0, os.path.abspath("_extension"))
import montepy


def _get_project_metadata():
    """Extract project metadata from package distribution."""
    try:
        dist = importlib.metadata.distribution("montepy")
    except importlib.metadata.PackageNotFoundError:
        return {}

    metadata = {
        "name": dist.metadata.get("Name", "MontePy"),
        "version": dist.metadata.get("Version", "unknown"),
        "description": dist.metadata.get("Summary", ""),
        "license": dist.metadata.get("License", "MIT"),
        "homepage": None,
        "authors": [],
        "keywords": [],
    }

    # Extract keywords
    if "Keywords" in dist.metadata:
        keywords_str = dist.metadata.get("Keywords", "")
        if keywords_str:
            metadata["keywords"] = [kw.strip() for kw in keywords_str.split(",")]

    # Extract homepage from project URLs
    if hasattr(dist, "metadata") and "Project-URL" in dist.metadata:
        urls = dist.metadata.get_all("Project-URL") or []
        for url_entry in urls:
            if url_entry.startswith("Homepage"):
                metadata["homepage"] = (
                    url_entry.split(", ", 1)[1] if ", " in url_entry else None
                )
                break

    # Extract authors from Author-Email field
    if "Author-Email" in dist.metadata:
        author_email = dist.metadata.get("Author-Email")
        if author_email:
            authors = []
            for entry in author_email.split(", "):
                entry = entry.strip()
                if entry:
                    authors.append(entry)
            metadata["authors"] = authors

    return metadata


_metadata = _get_project_metadata()

# -- Project information -----------------------------------------------------

project = "MontePy"
copyright = "2021 – 2026, Battelle Energy Alliance LLC."
author = ", ".join(_metadata.get("authors", []))

version = _metadata.get("version", "unknown")
release = version  # Will be true at website deployment.
# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.napoleon",
    "sphinx.ext.intersphinx",
    "sphinx.ext.extlinks",
    "sphinx.ext.doctest",
    "sphinx.ext.mathjax",
    "sphinx_autodoc_typehints",
    "sphinx_favicon",
    "sphinx_copybutton",
    "autodocsumm",
    "jupyterlite_sphinx",
    "schema_org",
    "mcnp_manuals",
    "sphinx_sitemap",
]

# -- Schema.org structured data ----------------------------------------------
# Drives JSON-LD injection via the schema_org extension.
# Only pages listed here get a <script type="application/ld+json"> block.
schema_org_configs = {
    "index": {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "MontePy",
        "description": _metadata.get("description", ""),
        "url": _metadata.get("homepage", "https://www.montepy.org/"),
        "applicationCategory": "Scientific/Engineering",
        "operatingSystem": "Linux, macOS, Windows",
        "license": "https://github.com/idaholab/MontePy/blob/main/LICENSE",
        "author": [
            {
                "@type": "Person",
                "name": author.split("<")[0].strip(),
            }
            for author in _metadata.get("authors", [])
        ],
        "softwareVersion": version,
        "downloadUrl": "https://pypi.org/project/montepy/",
        "keywords": ", ".join(_metadata.get("keywords", [])),
    },
    "faq": {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": "How do I fix a UnicodeDecodeError when opening an MCNP file in MontePy?",
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": (
                        "Try passing a different encoding to read_input(), such as "
                        "'utf8' or 'cp1252'. Alternatively, use the change_to_ascii "
                        "utility to remove all non-ASCII characters from the file."
                    ),
                },
            },
            {
                "@type": "Question",
                "name": "Will MontePy ever support MCNP output files?",
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": (
                        "No. MontePy is scoped to reading and writing MCNP input "
                        "files only. Output file parsing is outside the project scope."
                    ),
                },
            },
        ],
    },
}

# Add any paths that contain templates here, relative to this directory.
templates_path = ["_templates"]
favicons = [
    "monty.svg",
    "monty-192.png",
    "monty-32.png",
    "monty-32.ico",
]
html_logo = "monty.svg"

html_baseurl = os.environ.get(
    "READTHEDOCS_CANONICAL_URL", "https://www.montepy.org/en/stable/"
)
sitemap_url_scheme = "{link}"
html_extra_path = ["robots.txt", "foo.imcnp", "LICENSE"]

# jupyter lite
jupyterlite_config = "jupyter_lite_config.json"
jupyterlite_overrides = "jupyter_lite.json"
# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = ["_contents/*"]

# autodoc
autodoc_typehints = "both"
typehints_use_signature = True
typehints_use_signature_return = True
autodoc_typehints_description_target = "all"
autodoc_member_order = "groupwise"
autodoc_type_aliases = {
    "ty.PositiveInt": "montepy.types.PositiveInt",
    "ty.NegativeInt": "montepy.types.NegativeInt",
    "ty.NonNegativeInt": "montepy.types.NonNegativeInt",
    "ty.PositiveReal": "montepy.types.PositiveReal",
    "ty.NegativeReal": "montepy.types.NegativeReal",
    "ty.NonNegativeReal": "montepy.types.NonNegativeReal",
    "ty.VersionType": "montepy.types.VersionType",
    "ty.Integral": "numbers.Integral",
    "ty.Real": "numbers.Real",
    "ty.Iterable": "collections.abc.Iterable",
}
# Display the version
display_version = True
autodoc_default_options = {
    "autosummary": True,
    "show-inheritance": True,
    # "object" means the same as True, but as a string it lets a template's
    # own :inherited-members: value win; Sphinx overwrites it with True.
    "inherited-members": "object",
}

linkcheck_ignore = [
    "https://nucleardata.lanl.gov/.*",
    "https://mcnp.lanl.gov/.*",
    "https://www.osti.gov/.*",  # Ignore osti.gov URLs
    # GitHub returns 429/502 for link-checkers hitting issue/PR links in CI;
    # the :issue: and :pull: extlinks are validated by the PR workflow itself.
    r"https://github\.com/idaholab/MontePy/(issues|pull)/.*",
    "https://zenodo.org/.*",
    # The :manual*: roles generate thousands of links with a #fragment into
    # the MCNP manuals. Checking each one would hammer mcnp.lanl.gov (and get
    # the CI runners banned), and linkcheck can't validate PDF anchors anyway.
    # Links with a fragment are skipped; the bare PDF URLs, listed once in
    # index.rst, are still checked to catch moved files.
    r"https://mcnp\.lanl\.gov/pdf_files/.*#.*",
]

# -- External link configuration ---------------------------------------------
_MCNP_PDF_URL = "https://mcnp.lanl.gov/pdf_files/"
# The single source of truth for where the manuals live.
# When LANL moves the PDFs, only this table (and index.rst) needs updating.
MCNP_MANUAL_PDFS = {
    "1": "TechReport_1978_LANL_LA-7396-M_LGT.pdf",
    "2": "TechReport_1979_LANL_LA-7396-MRev.1_LGT.pdf",
    "3a": "TechReport_1986_LANL_LA-7396-MRev.2_BriesmeisterBoothEtAl.pdf",
    "4b": "TechReport_1997_LANL_LA-12625-M_Briesmeisterothers.pdf",
    "4c": "TechReport_2000_LANL_LA-13709-M_Briesmeisterothers.pdf",
    "x": "TechReport_2002_LANL_LA-UR-02-2607_Waters.pdf",
    "5": "TechReport_2003_LANL_LA-UR-03-1987Revised212008_SweezyBoothEtAl.pdf",
    "62": "TechReport_2017_LANL_LA-UR-17-29981_WernerArmstrongEtAl.pdf",
    "63": "TechReport_2022_LANL_LA-UR-22-30006Rev.1_KuleszaAdamsEtAl.pdf",
    "631": "TechReport_2024_LANL_LA-UR-24-24602Rev.1_KuleszaAdamsEtAl.pdf",
    "632": "TechReport_2026_LANL_LA-UR-26-23119Rev.1_KuleszaAdamsEtAl.pdf",
}
# Human readable names for the link text.
_MCNP_VERSION_NAMES = {
    "1": "MCNP 1",
    "2": "MCNP 2",
    "3a": "MCNP 3A",
    "4b": "MCNP 4B",
    "4c": "MCNP 4C",
    "x": "MCNPX",
    "5": "MCNP 5",
    "62": "MCNP 6.2",
    "63": "MCNP 6.3.0",
    "631": "MCNP 6.3.1",
    "632": "MCNP 6.3.2",
}
# Manuals with LaTeX named destinations that can be linked by section.
_MCNP_ANCHOR_VERSIONS = ("63", "631", "632")
# role suffix -> (PDF named destination prefix, link text prefix)
_MCNP_ANCHOR_KINDS = {
    "sec": ("section", "§"),
    "": ("subsection", "§"),  # the default
    "part": ("part", "part"),
    "chapter": ("chapter", "Ch."),
    "sub": ("subsubsection", "§"),
}


def _build_manual_extlinks():
    links = {}
    for ver, pdf in MCNP_MANUAL_PDFS.items():
        url = _MCNP_PDF_URL + pdf
        name = _MCNP_VERSION_NAMES[ver]
        if ver in _MCNP_ANCHOR_VERSIONS:
            for suffix, (dest, label) in _MCNP_ANCHOR_KINDS.items():
                links[f"manual{ver}{suffix}"] = (
                    f"{url}#{dest}.%s",
                    f"{name} manual {label} %s",
                )
        else:
            # No usable section anchors: these only link to a page.
            links[f"manual{ver}"] = (url + "#page=%s", f"{name} manual p. %s")
    return links


# Newest first; used by the mcnp-manuals directive to pick which manual stays visible.
mcnp_manual_versions = list(reversed(MCNP_MANUAL_PDFS))
# Lets docstrings use this heading without napoleon or docutils choking on it.
napoleon_custom_sections = [("MCNP Manual references", "rubric")]

# Roles are ``:manual<version>[sec|part|chapter|sub]:``, e.g. ``:manual632:``.
extlinks = {
    **_build_manual_extlinks(),
    "issue": ("https://github.com/idaholab/MontePy/issues/%s", "#%s"),
    "pull": ("https://github.com/idaholab/MontePy/pull/%s", "#%s"),
}


# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
github_url = "https://github.com/idaholab/MontePy"
html_theme = "pydata_sphinx_theme"
html_theme_options = {
    "navbar_start": ["navbar-logo", "project", "version"],
    "logo": {
        "alt_text": "MontePy documentation home.",
    },
    "icon_links": [
        {
            "name": "GitHub",
            "url": "https://github.com/idaholab/MontePy",
            "icon": "fa-brands fa-square-github",
            "type": "fontawesome",
        },
    ],
    "show_toc_level": 2,
}
html_sidebars = {
    "**": ["search-field.html", "sidebar-nav-bs.html", "sidebar-ethical-ads.html"]
}
apidoc_module_dir = "../../montepy"
apidoc_module_first = True
apidoc_separate_modules = True

suppress_warnings = [
    "epub.unknown_project_files",
    # autosummary.import_cycle is a cosmetic warning triggered by re-exporting
    # classes at the top-level montepy namespace (e.g. montepy.AxisPlane); safe
    # to suppress because the re-exports are intentional.
    "autosummary.import_cycle",
]

# -- Intersphinx mapping -----------------------------------------------------
# Allows cross-references to Python stdlib, NumPy, etc.
intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "numpy": ("https://numpy.org/doc/stable/", None),
}

# -- Nitpicky mode -----------------------------------------------------------
# Treat broken cross-references as warnings (CI promotes them to errors via -W).
nitpicky = True

# Exact (type, target) pairs that cannot be resolved and should be ignored.
nitpick_ignore = [
    ("py:attr", "type"),
    ("py:class", "type"),
    ("py:class", "montepy.input_parser.syntax_node.ShortcutNode.type"),
    ("py:class", "montepy.input_parser.syntax_node.ValueNode.type"),
    # sly has no intersphinx inventory; all sly.* cross-refs are unresolvable
    ("py:class", "sly.Parser"),
    ("py:class", "sly.Lexer"),
    ("py:class", "sly.lex.Token"),
    ("py:class", "sly.lex.Lexer"),
    ("py:class", "sly.yacc.Parser"),
    ("py:class", "sly.yacc.ParserMeta"),
    ("py:class", "sly.yacc.YaccProduction"),
    ("py:class", "InitInput"),
    # Subpackages referenced with :mod: in docs; autodoc indexes individual classes
    # but not the package-level modules themselves
    # typing.Union is not in the Python intersphinx inventory as a py:data target
    ("py:data", "typing.Union"),
    # Particle is re-exported at montepy.Particle but Sphinx indexes it under
    # montepy.particle.Particle (the defining module).
    ("py:class", "montepy.Particle"),
    # The private base class of the FM sets that name a material, shown by
    # :show-inheritance:.
    ("py:class", "montepy.data_inputs.tally_multiplier._MaterialPointer"),
    ("py:class", "montepy.data_inputs.tally_multiplier._MultiplierItem"),
    # Shorthand aliases used in docstrings that are not registered Sphinx targets.
    ("py:class", "np.ndarray"),
    # Internal type aliases in nuclide.py not exported to the public API.
    ("py:class", "MetaState"),
    ("py:class", "NuclideLike"),
    # sphinx-autodoc-typehints internal class surfaced when it can't resolve a
    # TypeAlias forward reference; harmless to suppress.
    ("py:class", "TypeAliasForwardRef"),
    # Napoleon misreads the bare Returns description in args_checked as a type;
    # the Returns section has been fixed but keep this as a safety net.
    ("py:class", "A decorated function that will do type and value checking at run time based on the annotation."),
    # Partial Annotated type string generated by sphinx-autodoc-typehints from
    # MetaState in nuclide.py docstrings.
    ("py:obj", "typing.Annotated[~numbers.Integral"),
    # Napoleon parses "optional" modifier as a standalone type in some complex
    # multi-alternative parameter type strings in _check_value.py docstrings.
    ("py:class", "optional"),
]

# Regex patterns for cross-reference targets that cannot be resolved.
nitpick_ignore_regex = [
    # sphinx_autodoc_typehints generates "self" and "self._attr" refs for some
    # return-type annotations; these cannot be resolved and are harmless
    (r"py:class", r"^self(\._\w+)?$"),
    # ty.* references arise when get_type_hints() falls back to raw annotation
    # strings and the module alias "ty" (for montepy.types) is not resolvable
    # by Sphinx even after autodoc_type_aliases remapping.
    (r"py:class", r"^ty\..+$"),
    # sphinx-autodoc-typehints expands Annotated metadata and tries to link the
    # inner validator function objects (e.g. greater_than.<locals>.wrapper).
    (r"py:class", r"^<function .+>$"),
    # autodoc_type_aliases remapping can produce quoted strings like
    # 'montepy.types.PositiveInt' when get_type_hints returns a ForwardRef.
    (r"py:class", r"^'[^']+'\s*$"),
    # collections.abc.Sequence's inherited count/index carry C-style docstrings
    # whose return annotations (e.g. "integer -- return number of occurrences
    # of value") are not resolvable cross-references
    (r"py:class", r"^integer -- return .*$"),
]


# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path = ["_static"]


def _extract_docstring_summary(obj):
    """Extract first sentence of docstring for SEO meta description."""
    if not obj.__doc__:
        return None
    doc = obj.__doc__.strip()
    lines = doc.split("\n")
    first_line = lines[0].strip()
    if not first_line:
        first_line = next((l.strip() for l in lines if l.strip()), None)
    if first_line and len(first_line) > 5:
        return first_line[:150]
    return None


def _add_meta_descriptions(app, docname, source):
    """Inject meta directives for API docs from Python docstrings."""
    if not docname.startswith("api/generated/"):
        return

    obj_name = docname.replace("api/generated/", "")
    try:
        parts = obj_name.split(".")
        obj = montepy
        for part in parts:
            obj = getattr(obj, part)

        summary = _extract_docstring_summary(obj)
        if summary:
            meta_directive = f".. meta::\n   :description lang=en: {summary}\n\n"
            source[0] = meta_directive + source[0]
    except (AttributeError, ImportError):
        pass


def _builtin_type_refs(app, doctree):
    """Link a bare ``type`` reference to the builtin, not a ``*.type`` attribute.

    Sphinx marks every type in a ``:type:`` or ``:rtype:`` field (which
    sphinx-autodoc-typehints writes from annotations such as ``type[Tally]``)
    as ``refspecific``. That makes it match any documented name ending in
    ``.type``, so ``type`` finds both ``ShortcutNode.type`` and
    ``ValueNode.type``: Sphinx warns that it's ambiguous and links to the first.
    Without the flag, the reference falls through to the builtin via
    intersphinx. Sphinx has no option for this; sphinx-autodoc-typehints
    removes the flag the same way for the types in attribute headers.
    """
    for node in doctree.findall(addnodes.pending_xref):
        if (
            node.get("refdomain") == "py"
            and node.get("reftype") == "class"
            and node.get("reftarget") == "type"
            and "refspecific" in node.attributes
        ):
            del node["refspecific"]


_TYPE_ALIAS_TARGETS = {
    target
    for target in autodoc_type_aliases.values()
    if target.startswith("montepy.types.")
}


def _type_alias_refs(app, doctree):
    """Link ``montepy.types`` names to their entries.

    Docstrings write types the way the annotations do, such as
    ``ty.PositiveInt`` or ``ty.Integral``; these are looked up in
    ``autodoc_type_aliases``. And autodoc writes an alias such as
    ``ty.PositiveInt`` as a class reference, but the aliases are documented as
    data, and a class reference never finds a data entry.
    """
    for node in doctree.findall(addnodes.pending_xref):
        if node.get("refdomain") != "py" or node.get("reftype") != "class":
            continue
        target = autodoc_type_aliases.get(node.get("reftarget"), node.get("reftarget"))
        node["reftarget"] = target
        if target in _TYPE_ALIAS_TARGETS:
            node["reftype"] = "data"


def setup(app):
    app.connect("source-read", _add_meta_descriptions)
    app.connect("doctree-read", _builtin_type_refs)
    app.connect("doctree-read", _type_alias_refs)
