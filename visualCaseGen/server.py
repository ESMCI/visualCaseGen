"""FastAPI server for the vCG kernel (stateless design).

Each POST /vcg/step replays the full assignment history sent by the browser,
optionally appends one new assignment, then returns the full session state.
No session objects are stored server-side.

Run with:
    uvicorn visualCaseGen.server:app --port 8765
or via:
    vcg explore [--port 8765] [--cesmroot PATH]
"""

import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ProConPy.kernel.engine import Engine
from ProConPy.kernel.session import Session
from ProConPy.kernel.spec import stages as spec_stages
from visualCaseGen.cime_interface import CIME_interface
from visualCaseGen.derived import compset_long_name
from visualCaseGen.specs.cesm_spec import cesm_spec
from visualCaseGen.specs.cime_catalog import Catalog

logger = logging.getLogger(__name__)

_catalog: Optional[Catalog] = None
_spec = None
_engine: Optional[Engine] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _catalog, _spec, _engine
    cesmroot = os.environ.get("VCG_CESMROOT")
    logger.info("Loading CIME catalog%s", f" from {cesmroot}" if cesmroot else "")
    _catalog = Catalog(CIME_interface(cesmroot))
    _spec = cesm_spec(_catalog)
    _engine = Engine(_spec)
    logger.info("vCG kernel ready, active stage: ComponentSet")
    yield


app = FastAPI(title="vCG explorer", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


class Assignment(BaseModel):
    var: str
    value: str


class StepRequest(BaseModel):
    assignments: list[Assignment] = []
    assign: Optional[Assignment] = None


class OptionOut(BaseModel):
    value: str
    valid: Optional[bool]


class VariableOut(BaseModel):
    name: str
    label: Optional[str]
    value: Optional[str]
    editable: bool
    options: list[OptionOut]


class StageOut(BaseModel):
    name: str
    status: str
    variables: list[VariableOut]


class StepResponse(BaseModel):
    accepted: bool = True
    reason: Optional[str] = None
    lname: Optional[str] = None
    active: Optional[str] = None
    stages: list[StageOut]


def _build_response(
    session: Session, accepted: bool = True, reason: Optional[str] = None
) -> StepResponse:
    lname = compset_long_name(session, _catalog)
    stages_out = []
    for stage in spec_stages(session.spec.pipeline):
        status = session.status(stage.name)
        vars_out = []
        for vname in stage.variables:
            view = session.views[vname]
            d = view.display()
            opts = [OptionOut(value=str(o.value), valid=o.valid) for o in d.options]
            vars_out.append(
                VariableOut(
                    name=vname,
                    label=d.label,
                    value=d.text if d.text else None,
                    editable=d.editable,
                    options=opts,
                )
            )
        stages_out.append(StageOut(name=stage.name, status=status, variables=vars_out))
    return StepResponse(
        accepted=accepted,
        reason=reason,
        lname=lname,
        active=session.active,
        stages=stages_out,
    )


# async def on purpose: FastAPI runs a plain def in a threadpool, and the shared
# engine's Z3 context is not thread-safe (requests on other threads segfault in
# Z3_solver_check_assumptions). Here every request runs on the event-loop thread,
# the one lifespan built the engine on, one at a time.
@app.post("/vcg/step", response_model=StepResponse)
async def step(req: StepRequest) -> StepResponse:
    session = Session(_spec, _engine)
    for a in req.assignments:
        result = session.assign(a.var, a.value)
        if not result:
            return _build_response(session, accepted=False, reason=result.reason)
    if req.assign is not None:
        result = session.assign(req.assign.var, req.assign.value)
        if not result:
            return _build_response(session, accepted=False, reason=result.reason)
    return _build_response(session)


@app.get("/vcg/health")
def health():
    return {"status": "ok", "ready": _spec is not None}
