"""Synthetic deliberately-vulnerable fixture — DO NOT "fix".

This file exists only to exercise the security_scanners adapter integration.
Every "vulnerability" below is non-functional dead code containing SYNTHETIC
strings; no requirement below pins a real dependency (the requirements.txt
file in this directory is never installed).
"""
import pickle
import subprocess


# Synthetic GitHub classic PAT-shaped token (never valid, scanner fixture).
GITHUB_TOKEN = "ghp_Qj6Kx2mBv8PtY3Rw9Ls4Zn7Hf1Dc5Gh0AeUa"


def run_expression(expr: str):
    return eval(expr)  # deliberately unsafe — scanner fixture only


def load_state(data: bytes):
    return pickle.loads(data)  # deliberately unsafe — scanner fixture only


def run_cmd(arg: str):
    subprocess.run("echo " + arg, shell=True)  # deliberately unsafe — fixture only
