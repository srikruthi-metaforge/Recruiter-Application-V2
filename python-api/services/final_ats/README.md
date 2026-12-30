# Final ATS for the unified Python API

Run from the python-api directory with the API virtual environment active.
The service reads data/skills_taxonomy.json and models/minilm relative to this package.
The model directory is local to each deployment and excluded from Git.

For a fresh installation, run these commands from python-api.

    python -m pip install -r requirements.txt -r services/final_ats/requirements-semantic.txt
    python services/final_ats/setup_model.py
    python -m unittest discover -s services/final_ats/tests

The setup script verifies the tokenizer and model against pinned hashes and downloads
only missing or mismatched assets. For offline deployment copy the verified model.onnx
and tokenizer.json into services/final_ats/models/minilm and install the runtime for
the target platform. The local Windows tokenizer runtime is machine-specific.

Restart the unified API after migration. Check services.final_ats.capabilities in
GET /health for localMiniLMReady and taxonomyFound. The standalone Streamlit UI and
its evaluation scripts remain separate and are not required by the API.

## Portal score

The Add Candidates panel uses data.portal.score. ATS_ENGINE=v3 in the unified
API .env selects the local V3 engine. ATS_ENGINE=standalone restores the
original compatibility calculation. If V3 fails, the API returns the standalone
score and data.portal.engine identifies the selected engine.

Both the legacy diagnostic fields and standalone results remain available.
V3 uses the existing MiniLM ONNX model, deterministic evidence matching and
the package data/v3_skills.json knowledge base. It does not use external APIs.
Scores are provisional estimates of documented job fit. V3's benchmark uses
constructed pairings and needs independent, held-out recruiter labels.
Restart the API after changing ATS_ENGINE.

## V3.1

Set ATS_ENGINE=v3.1 to enable the revised scorer after validation. It uses
the standalone weights (40% skill, 30% semantic, 20% experience, 10%
education by default), V3 requirement extraction and full-document MiniLM.
Skills are scored once using direct, listed, related or contextual evidence.
Preferred requirements have half the weight of required ones within the skill
component. Semantic credit requires a shared factual anchor in work evidence.
Experience distinguishes dated relevant duration from contextual estimates.
The legacy V3 and standalone configurations remain selectable. The local configuration selects ATS_ENGINE=v3.1.

## Final validated optimization

Use the Add Candidates panel to export an optimization package when the
unseen review targets pass. The package contains only document hashes and
review scores/components. A trusted backend operator can inspect and apply
it from python-api:

    python -m services.final_ats.optimize check ats-optimization-package.json
    python -m services.final_ats.optimize activate ats-optimization-package.json
    python -m services.final_ats.optimize status
    python -m services.final_ats.optimize rollback

The command independently recomputes the proposal using the calibration
ratings and measures the untouched validation group. It writes a separate
V3.1 weight profile only if validation meets both targets. The running
V3.1 engine reads this profile directly; standalone scoring is unaffected.
Rollback archives the profile and restores the baseline. The existing
baseline-review workflow rejects calibrated revisions to prevent mixing
different scoring formulas. Roll back before a new baseline calibration.

## V4 fixed formula

V4 is the default (ATS_ENGINE=v4), with weights fixed to 40% skill matching, 30%
semantic similarity, 20% experience, and 10% education. V4 uses full-document
and requirement-level similarities, supplemental JD requirements and general
versus explicitly relevant experience handling. V3.1 and standalone remain
available as fallback configurations. V4 review exports have their own
revision. In-app validation remains available, while weight calibration for
V4 evaluates the fixed formula instead of generating alternative weights.
