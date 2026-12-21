.. meta::
   :description lang=en:
        This guide provides details on how MontePy works,
        and guidance on how to make contributions.
        MontePy is the most user-friendly Python library for reading, editing, and writing MCNP input files.

Developer's Reference
=====================

MontePy can be thought of as having two layers: the syntax, and the semantic layers.
The syntax layers handle the boring syntax things: like multi-line cards, and comments, etc.
The semantic layer takes this information and makes sense of it, like what the material number in a cell card is.

.. note::

   Punchcards are dead.
   For this reason MontePy refrains from using antiquated terminology like "cards" and "decks".
   Instead MontePy refers to "inputs", and "files" or "problems".

.. note::
   Demo code is based on `tests/inputs/test.imcnp`.
   You can load this with:

    .. testcode::

        import montepy
        problem = montepy.read_input("tests/inputs/test.imcnp")



Setting up for Development
--------------------------

MontePy includes an extension written in Rust,
so installing from a source checkout requires a Rust toolchain.
Install one with `rustup <https://rustup.rs>`_, then run:

.. code-block:: bash

    pip install -e ".[develop]"

Users who install a released wheel from PyPI do not need Rust.

Python changes take effect immediately, but Rust changes do not.
Run the install command again after changing, or pulling changes to, ``src/``, ``Cargo.toml``, or ``Cargo.lock``.

Editable installs build the Rust code in debug mode.
Before measuring performance, build in release mode:

.. code-block:: bash

    SETUPTOOLS_RUST_CARGO_PROFILE=release pip install -e .

When changing the Rust code, run these before opening a pull request:

.. code-block:: bash

    cargo fmt
    cargo clippy --lib --tests -- -D warnings
    cargo test --lib

``cargo test`` links against Python,
so the interpreter it finds needs its shared library, ``libpython``, for the same version.

Building Packages
^^^^^^^^^^^^^^^^^

To build a source distribution and a wheel for your own platform:

.. code-block:: bash

    python -m build

Release wheels are built and tested in CI with `cibuildwheel <https://cibuildwheel.pypa.io>`_,
which is configured in ``pyproject.toml``.
CI does this on pull requests into ``main``.

The JupyterLite demos in the documentation can only install a WebAssembly wheel.
To include MontePy in a local documentation build, first build that wheel into ``dist/``.
This needs Python 3.14:

.. code-block:: bash

    rustup target add wasm32-unknown-emscripten
    pip install cibuildwheel
    cibuildwheel --platform pyodide --output-dir dist

Package Structure
-----------------

Top Level
^^^^^^^^^
The top level of the package is reserved for only a select few objects.
All children of :class:`~montepy.numbered_object_collection.NumberedObjectCollection` can live here.
The other allowed classes are: ``Exceptions``, :class:`~montepy.mcnp_object.MCNP_Object`, :class:`~montepy.MCNP_Problem`, :class:`~montepy.Cell`,
:class:`~montepy.particle.Particle`, and :class:`~montepy.Universe`.
Utility functions are allowed at this level as well.


input_parser
^^^^^^^^^^^^
The ``montepy.input_parser`` contains all functions and classes involved in syntax parsing.
Generally this is all invoked through :func:`~montepy.input_parser.input_reader.read_input`,
which returns an :class:`~montepy.MCNP_Problem` instance.


data_inputs
^^^^^^^^^^^
This package is for all :class:`~montepy.mcnp_object.MCNP_Object` children that should exist
in the data block in an MCNP input.
For example :class:`~montepy.Material` lives here.

surfaces
^^^^^^^^
This package contains all surface classes.
All classes need to be children of :class:`~montepy.Surface`.
Nearly all classes that are necessary are now implemented.

.. toctree::
   :maxdepth: 2

   devguide/type_enforcement
   devguide/jit_parsing
   devguide/syntax_trees
   devguide/mcnp_object
   devguide/collections_dev
   devguide/cell_modifier
   devguide/pointers_generators

