"""Router: ``obb.mindwalk.facts()``, ``.filings()``, ``.documents()``, ``.document()``, ``.search()``."""

from openbb_core.app.model.command_context import CommandContext
from openbb_core.app.model.example import APIEx
from openbb_core.app.model.obbject import OBBject
from openbb_core.app.provider_interface import ExtraParams, ProviderChoices, StandardParams
from openbb_core.app.query import Query
from openbb_core.app.router import Router

router = Router(prefix="", description="MindWalk Holdings Corp. (Nasdaq: HYFT) investor facts and SEC filings from the company's own agent host.")


@router.command(model="MindwalkCompanyFacts", examples=[APIEx(parameters={"provider": "mindwalk"})])
async def facts(cc: CommandContext, provider_choices: ProviderChoices, standard_params: StandardParams, extra_params: ExtraParams) -> OBBject:
    """The published company facts, each with the filing that states it."""
    return await OBBject.from_query(Query(**locals()))


@router.command(model="CompanyFilings", examples=[APIEx(parameters={"provider": "mindwalk", "form_type": "6-K", "limit": 20})])
async def filings(cc: CommandContext, provider_choices: ProviderChoices, standard_params: StandardParams, extra_params: ExtraParams) -> OBBject:
    """SEC filings of the last five years, newest first, each with its documents identified in plain language."""
    return await OBBject.from_query(Query(**locals()))


@router.command(model="MindwalkFiledDocuments", examples=[APIEx(parameters={"provider": "mindwalk", "kind": "press_release"})])
async def documents(cc: CommandContext, provider_choices: ProviderChoices, standard_params: StandardParams, extra_params: ExtraParams) -> OBBject:
    """One row per filed document, with the URL of its text where the host serves it."""
    return await OBBject.from_query(Query(**locals()))


@router.command(
    model="MindwalkFiledDocument",
    examples=[APIEx(parameters={"provider": "mindwalk", "accession_number": "0001193125-26-483128", "document": "hyft-ex99_1"})],
)
async def document(cc: CommandContext, provider_choices: ProviderChoices, standard_params: StandardParams, extra_params: ExtraParams) -> OBBject:
    """One filed document, word for word as filed, as markdown."""
    return await OBBject.from_query(Query(**locals()))


@router.command(model="MindwalkSearch", examples=[APIEx(parameters={"provider": "mindwalk", "query": "Ebola vaccine"})])
async def search(cc: CommandContext, provider_choices: ProviderChoices, standard_params: StandardParams, extra_params: ExtraParams) -> OBBject:
    """Keyword search over the facts, FAQ, filings and the text of filed documents."""
    return await OBBject.from_query(Query(**locals()))
