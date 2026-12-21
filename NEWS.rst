montepy 1.6.0b2.dev190+gf956a018d (2026-12-20)
==============================================

Features Added
--------------

- Added support for just-in-time parsing. (:issue:`529`)
- Add _checkvalue.py_ to codebase. (:issue:`687`)
- Added ``HalfSpace.mcnp_str`` and ``HalfSpace.format_for_mcnp_input`` to print just a cell's geometry as it would appear in an MCNP input. (:issue:`942`)
- Added :meth:`~montepy.numbered_object_collection.NumberedObjectCollection.get_by_comment` to find numbered objects by comment text or regular expression. (:issue:`982`)


Bugs Fixed
----------

- Fixed the complement of a surface half-space, such as ``~(+surf)``, being written as ``#1``, the complement of cell 1, or ``#-1``, which is invalid. It is now written as the opposite half-space, ``-1``, as MCNP does not allow ``#(1)``. (:issue:`1067`)
- Fix issue where setting one periodic surface type prevented setting any others. (:issue:`1069`)


Performance Improvement
-----------------------

- Add just-in-time parsing which can significantly improve performance for working with large models under some circumstances. (:issue:`529`)
