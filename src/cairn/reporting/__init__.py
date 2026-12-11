"""Reporting (roadmap phase 6, ADR 0055), in the schema `reporting`: saved searches and favourites (step 6).

A saved search is a query of the filter engine of the cmdb module (ADR 0052) with a name: running it runs the engine
as the caller. Other modules import only `cairn.reporting.api`.
"""
