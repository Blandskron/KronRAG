"""Qué adaptador calcula los vectores de una conexión."""

from kronrag.providers import EmbeddingModel, Target
from kronrag.providers.local import ADDRESS, LocalEmbeddings
from kronrag.providers.openai_compatible import OpenAICompatible


def embeddings(target: Target) -> EmbeddingModel:
    return LocalEmbeddings(target) if target.base_url == ADDRESS else OpenAICompatible(target)
