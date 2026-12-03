@echo off
rem ============================================================
rem  WePocketModel test project - settings
rem  Edit ONLY the values in this file. See README.md (Korean).
rem  This file is ASCII only on purpose: Korean text in .bat
rem  breaks under some Windows code pages (a BOM is worse).
rem ============================================================

rem  Model to use. 4B is the default (RTX 3060 Ti 12GB).
rem  To fall back to 2B, change the next line to:
rem      set "WEPM_MODEL=tencent/WePocketModel1.0-2B"
rem  then run 02_download_model.bat again (about 4.5GB more).
set "WEPM_MODEL=tencent/WePocketModel1.0-4B"

rem  Python version that uv uses to build .venv (3.10-3.13 supported).
set "WEPM_PYTHON_VERSION=3.12"

rem  PyTorch CUDA wheel tag: cu128 = CUDA 12.8 build.
set "WEPM_CUDA_TAG=cu128"

rem  Free VRAM (GiB) the CUDA loader waits for before loading.
rem  Leave EMPTY to use the official default (weights + 2GiB).
rem  Put a number here if loading refuses to start, e.g.
rem      set "WEPM_MIN_FREE_GIB=0.5"
set "WEPM_MIN_FREE_GIB="

rem  Optional: keep checkpoints outside the project folder.
rem  Default is empty = .\checkpoints\<model name>
set "WEPM_CHECKPOINT_DIR="

rem  ------------------------------------------------------------
rem  LoRA (steps 08/09). Pipeline check, not quality training.
rem  Adapter folder used by 09. Leave EMPTY to take the newest
rem  run under results\lora automatically.
set "WEPM_LORA_ADAPTER="

rem  Optimizer steps and context cap for 08. Small on purpose.
rem  Raise them later if you ever want a real training run.
set "WEPM_LORA_MAX_STEPS=8"
set "WEPM_LORA_SEQ_LEN=256"
