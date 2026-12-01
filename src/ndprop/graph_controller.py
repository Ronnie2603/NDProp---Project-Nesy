import torch
from torch import Tensor, nn


def mean_adjacency(edges: Tensor, num_sources: int, num_targets: int, reference: Tensor) -> Tensor:
    """Build a target-by-source adjacency for mean message aggregation."""
    sources, targets = edges
    degree = torch.bincount(targets, minlength=num_targets).to(dtype=reference.dtype)
    weights = degree[targets].reciprocal()
    return torch.sparse_coo_tensor(
        torch.stack((targets, sources)), weights, (num_targets, num_sources)
    ).coalesce()


class GraphDecisionEncoder(nn.Module):
    """Pass signed body messages from atoms to rules, then from rules to heads."""

    def __init__(self, hidden_dim: int) -> None:
        super().__init__()
        self.positive = nn.Linear(3, hidden_dim)
        self.negative = nn.Linear(3, hidden_dim, bias=False)
        self.atom = nn.Linear(3, hidden_dim)
        self.head = nn.Linear(hidden_dim, hidden_dim, bias=False)

    @staticmethod
    def aggregate(adjacency: Tensor, features: Tensor) -> Tensor:
        # Logical dimensions share the graph and weights but exchange no messages.
        pooled = torch.sparse.mm(adjacency, features.flatten(start_dim=1))
        return pooled.reshape(adjacency.size(0), features.size(1), features.size(2))

    def forward(
        self, features: Tensor, graph: tuple[Tensor, Tensor, Tensor], atom_seed: Tensor | None
    ) -> Tensor:
        positive, negative, heads = graph
        rules = torch.tanh(
            self.positive(self.aggregate(positive, features))
            + self.negative(self.aggregate(negative, features))
        )
        atoms = self.atom(features) + self.head(self.aggregate(heads, rules))
        if atom_seed is not None:
            atoms = atoms + atom_seed.reshape_as(atoms)
        return torch.tanh(atoms)
