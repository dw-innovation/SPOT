"""The request and answer bodies of `POST /transform-sentence-to-imr` (pydantic only, so the route can be declared
without loading the LLM client or the converter)."""

from typing import Dict, List, Optional

from pydantic import BaseModel


class Response(BaseModel):
    """
    Response model returned by the `/transform-sentence-to-imr` endpoint.

    Attributes:
        timestamp (str): Time when the inference was made.
        imr (Dict): The final IMR (intermediate representation) result.
        inputSentence (str): The input sentence as the user wrote it.
        status (str): Status of the request (e.g., 'success', 'error').
        rawOutput (object): Raw model output before adaptation.
        modelVersion (str): Identifier for which model was used.
        error (Optional[str]): Optional error message (only present on error).
        prompt (Optional[str]): Optional prompt sent to the model.
        warnings (List[Dict]): What the user should be told about the search, e.g. an object
            left out because no OSM tags were found for it ({"type": "objectDropped", "name",
            "relationsDropped", "message"}); empty when nothing was left out.
    """

    timestamp: str
    imr: Dict
    display: List[Dict]
    warnings: List[Dict] = []
    inputSentence: str
    rawOutput: object
    status: str
    modelVersion: str
    error: Optional[str] = None
    prompt: Optional[str] = None


class HTTPErrorResponse(BaseModel):
    """
    Response model returned in case of an HTTP error.

    Attributes:
        message (str): Description of the error.
        status (str): Error status indicator (e.g., 'error').
    """

    message: str
    status: str


class RequestBody(BaseModel):
    """
    Expected request body for the `/transform-sentence-to-imr` endpoint.

    Attributes:
        sentence (str): Sentence to be processed by the model.
        model (str): Model key to use ('llmhub', the LLM hub).
        username (str): Username of the requester.
        environment (str): Execution environment (e.g., dev, prod).
    """

    sentence: str
    model: str
    username: str
    environment: str
