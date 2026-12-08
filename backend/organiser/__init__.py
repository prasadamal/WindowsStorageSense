"""
"Organise my PC": give each drive a job, then let the app move personal files
into tidy, dated folders, with many easy options.

* ``settings``  drive roles, which folders to organise, layout choices,
                simple switches and custom rules (with presets)
* ``classify``  what a file is (photo, screenshot, video, document...) and its date
* ``walk``      finds files and whole folders to organise, safely
* ``planner``   pure: turns files + settings into a list of operations
* ``executor``  carries out a plan with a journal, verification and undo
* ``api``       /organiser/* routes

Nothing is moved until the user has seen the plan and pressed Apply. Every
move is journaled and can be undone. Installed games are never moved file by
file (their launchers would break); the plan explains how to move them with
the launcher instead.
"""
