.. meta::
   :description lang=en:
        MontePy testing standards: pytest practices, test organization, and migration from unittest.

Testing
=======

Pytest is the official testing framework for MontePy.
In the past it was unittest, and so the test suite is in a state of transition.
Here are the principles for writing new tests:

#. Do not write any new tests using ``unittest.TestCase``.
#. Use ``assert`` and not ``self.assert...``, even if it's available.
#. `parametrizing <https://docs.pytest.org/en/7.1.x/example/parametrize.html>`_ is preferred over verbose tests.
#. Use `fixtures <https://docs.pytest.org/en/7.1.x/reference/reference.html#pytest.fixture>`_.
#. Use property based testing with `hypothesis <https://hypothesis.readthedocs.io/en/latest/>`_, when it makes sense.
   This is generally for complicated functions that users use frequently, such as constructors.
   See this `tutorial for an introduction to property based testing
   <https://semaphore.io/blog/property-based-testing-python-hypothesis-pytest>`_.

Test Organization
-----------------

Tests are organized in the ``tests`` folder in the following way:

#. Unit tests are in their own files for each class or a group of classes.
#. Integration tests go in ``tests/test_*integration.py``. New integration files are welcome.
#. Interface tests with other libraries, e.g., ``pickle`` go in ``tests/test_interface.py``.
#. Test classes are preffered to organize tests by concepts.
   Each MontePy class should have its own test class. These should not subclass anything.
   Methods should accept ``_`` instead of ``self`` to note that class structure is purely organizational.

Writing Tests
-------------

#. Test the behavior a user sees, through the public API, rather than private helpers.
   A private method only needs its own test for a case the public API can't reach.
#. The rule is 100% patch coverage, with no newly uncovered code.
   Every line a pull request adds or changes must be run by a test, and no line the tests ran
   before may become uncovered, e.g. because a change means a test no longer reaches it.
   Check this before you push with ``coverage run -m pytest`` and ``coverage report``.
   If no test can reach a line, the line probably isn't needed.
#. A bug fix comes with a test that fails without the fix.
#. A test that edits an object checks the MCNP text it writes, with
   :meth:`~montepy.mcnp_object.MCNP_Object.format_for_mcnp_input` or ``mcnp_str()``,
   and that the text reads back to the same values.
   Comparing values alone misses broken spacing, lost comments, and shortcuts that are written
   wrongly.
#. Cover every form of the syntax the code accepts, e.g. each shortcut and comment position,
   not only the simplest one.
#. Don't build a problem from scratch in each test.
   Load one of the inputs in ``tests/inputs/``, such as ``tests/inputs/test.imcnp``, in a
   module-scoped fixture, and give each test that changes it a copy with
   :meth:`~montepy.MCNP_Problem.clone`::

       @pytest.fixture(scope="module")
       def simple_problem():
           return montepy.read_input(Path("tests") / "inputs" / "test.imcnp")


       @pytest.fixture
       def cp_simple_problem(simple_problem):
           return simple_problem.clone()

   Add to an existing input in ``tests/inputs/`` when it's close to what a test needs, and only
   add a new file when it isn't.
#. Keep test inputs valid MCNP, unless the test is of how an invalid input fails.

Test Migration
--------------

Currently the test suite does not conform to these standards fully.
Help with making the migration to the new standards is appreciated.
So don't think something is sacred about a test file that does not follow these conventions.
