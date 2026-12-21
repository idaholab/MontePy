.. meta::
   :description lang=en:
        How MontePy objects refer to each other, and how renumbering an object updates every input that refers to it.

.. _linking-docs:

Links Between Objects and Renumbering
=====================================

MCNP inputs refer to each other by number: a cell input names its material number and its
surface numbers, and a surface input may name a transform number.
In MontePy these references are objects, not numbers:
:attr:`montepy.Cell.material` is a :class:`~montepy.Material`.
This is what lets a user renumber a material and have every cell that uses it written with the
new number.

The machinery described here already exists.
Before writing a new way to find, link, or renumber objects, use these pieces.

Storing a Reference
-------------------

A reference to another object is a property made with one of the decorators in
:mod:`montepy.utilities`:

:func:`~montepy.utilities.make_prop_pointer`
   For an attribute that holds an object, e.g. :attr:`montepy.Cell.geometry`.
   It can check the type of a new value, coerce it, and run a validator.

:func:`~montepy.utilities.prop_pointer_from_problem`
   For a reference to an object in one of the problem's collections, e.g. the cell's material.
   The first time the property is read, the object is taken from the problem's collection by
   the number read from the input, and stored.
   If there's no object with that number, a :class:`~montepy.exceptions.BrokenObjectLinkError` is
   raised.

For example, :attr:`montepy.Cell.material`:

.. code-block:: python

    # keyword args included for readability
    @prop_pointer_from_problem(
        hidden_param = "_material",
        id_param = "old_mat_number",
        prob_collection_param = "materials",
        base_type = (Material, type(None)),
        deletable=True,
    )
    @needs_full_ast
    def material(self):
        """The Material object for the cell."""
        pass

The number used to find the object is the one read from the input
(``old_mat_number``, kept in a :class:`~montepy.input_parser.syntax_node.ValueNode` with
:func:`~montepy.utilities.make_prop_val_node`), not a current number.
Until the link is made, that number is the only thing that identifies the object.
Don't search the problem with an object's current number: it may already have been changed.

Writing a Reference
-------------------

An object doesn't store the numbers of the objects it refers to.
It writes their current numbers into its syntax tree when it is written, in
:meth:`~montepy.mcnp_object.MCNP_Object._update_values`.
For example :class:`~montepy.Cell` does:

.. code-block:: python

    def _update_values(self):
        if self.material is not None:
            mat_num = self.material.number
        else:
            mat_num = 0
        self._tree["material"]["mat_number"].value = mat_num
        ...

Renumbering
-----------

Setting :attr:`~montepy.numbered_mcnp_object.Numbered_MCNP_Object.number` calls
``_number_validator``, which:

#. checks the new number is free in the collection that owns the object, with
   :meth:`~montepy.numbered_object_collection.NumberedObjectCollection.check_number`;
#. links every object that may refer to this one, with ``_find_impacted_parents`` (see below);
#. updates the collection's number lookup with ``_update_number``.

To add a check on a new number, override ``_number_validator`` and call ``super()``.
Don't rewrite the ``number`` setter.

Finding the Objects That Refer to This One
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A parent object that hasn't read its reference yet will look it up by the number in its input.
If the referenced object were renumbered first, that lookup would fail or find the wrong
object.
So before a number changes, ``_find_impacted_parents`` makes every possible parent read its
reference, which links it to the object.
After that, the parent writes the object's new number.

Each numbered class says which parents may refer to it with the static method
``_parent_collections``.
It returns tuples of:

#. the name of the problem's collection of parents, e.g. ``"cells"``;
#. the parent property that refers to this object, e.g. ``"material"``, or a tuple of
   properties to follow, e.g. ``("fill", "transform")``;
#. whether that property is a container of such objects, e.g. a cell's surfaces.

For example, :class:`~montepy.Surface` and :class:`~montepy.Transform`:

.. code-block:: python

    # Surface
    @staticmethod
    def _parent_collections():
        return (("cells", "surfaces", True), ("surfaces", "periodic_surface", False))

    # Transform
    @staticmethod
    def _parent_collections():
        return (
            ("surfaces", "transform", False),
            ("cells", ("fill", "transform"), False),
        )

:meth:`~montepy.numbered_object_collection.NumberedObjectCollection.search_parent_objs_by_child`
then searches each parent's input text for the number, and reads the property of the ones that
may have it.
A new kind of reference only needs a new entry in ``_parent_collections``.

Linking and Just-in-Time Parsing
--------------------------------

With :ref:`jit-parsing` most inputs aren't fully parsed until they are used.
Reading a property parses its object, so code that reads a property of every object in a
problem parses the whole problem.
For a large problem that can take several minutes.

* A lookup over many objects, such as renumbering or a reverse lookup like
  :attr:`montepy.Surface.cells`, should first rule out the unparsed objects whose input text
  can't refer to the object, with :meth:`~montepy.mcnp_object.MCNP_Object.search`, and only parse
  the rest.
  Remember that a shortcut, such as ``1 3I 5``, makes numbers that aren't in the text.
* Link to an object when the reference is read, not when the input is parsed, so that parsing
  one input doesn't parse the inputs it refers to.
* Reverse lookups are generators, so they are never stale (see :ref:`pointers-generators`).

Adding a New Reference
----------------------

#. Keep the number read from the input in a ``ValueNode``, e.g. ``_old_mat_number``, and
   expose it with :func:`~montepy.utilities.make_prop_val_node`.
#. Make the reference a property with
   :func:`~montepy.utilities.prop_pointer_from_problem` and
   :func:`~montepy.utilities.needs_full_ast`.
#. Write the object's current number in ``_update_values``.
#. Add the parent collection and property to the referenced class's ``_parent_collections``.
#. Test renumbering the referenced object both before and after the property is first read,
   and check that the parent's output has the new number.
