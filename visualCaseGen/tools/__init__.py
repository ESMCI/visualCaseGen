"""The tools of a custom grid, without widgets.

They consist of:
 - mom6_forge: the notebook that makes a new MOM6 grid, and the files it must write.
 - clm_modifiers: CESM's mesh mask modifier and fsurdat modifier.
 - runoff_map: a standard or new runoff to ocean map.
 - ww3_input: the WW3 input files of a new ocean grid.
 - case_creator: the case creator, as a tool of the launch stage.
Each module has plain functions, which read a configuration (see visualCaseGen.configuration),
and a Tool (see ProConPy.frontends.tools), which a frontend runs.
"""
