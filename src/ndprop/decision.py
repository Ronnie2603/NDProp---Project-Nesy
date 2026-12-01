from __future__ import annotations

from typing import NamedTuple

import torch
from torch import Tensor, nn


class Relation(NamedTuple):
    atoms: Tensor
    rules: Tensor
    atom_scale: Tensor
    rule_scale: Tensor


def _degree_scale(indices: Tensor, size: int, like: Tensor) -> Tensor:
    # Scale the sum so that degrees inform the model without linear message growth.
    degrees = like.new_zeros(size).index_add_(0, indices, like.new_ones(indices.numel()))
    return degrees.clamp_min_(1).rsqrt_().view(size, 1, 1)


def _aggregate(messages: Tensor, source: Tensor, target: Tensor, scale: Tensor) -> Tensor:
    pooled = messages.new_zeros((scale.size(0), *messages.shape[1:]))
    return pooled.index_add_(0, target, messages.index_select(0, source)) * scale


class GraphDecision(nn.Module):
    """One round of bidirectional message passing on the ASP incidence graph."""

    def __init__(self, hidden_dim: int) -> None:
        super().__init__()
        # A compact embedding limits the activation memory per rule and edge.
        message_dim = max(1, hidden_dim // 4)
        relation_features = 3 * message_dim
        self.atom_encoder = nn.Linear(3, hidden_dim)
        self.atom_to_rule = nn.Linear(hidden_dim, relation_features, bias=False)
        self.rule_update = nn.Linear(relation_features, message_dim)
        self.rule_to_atom = nn.Linear(message_dim, relation_features, bias=False)
        self.atom_update = nn.Linear(hidden_dim + relation_features, hidden_dim)

    @staticmethod
    def prepare_relations(
        edge_pos: Tensor,
        edge_neg: Tensor,
        head_edge: Tensor,
        num_atoms: int,
        num_rules: int,
        like: Tensor,
    ) -> tuple[Relation, ...]:
        # Body edges are stored as atom -> rule, while heads are stored as rule -> atom.
        head_rules, head_atoms = head_edge.reshape(2, -1)
        incidences = (edge_pos.reshape(2, -1), edge_neg.reshape(2, -1), (head_atoms, head_rules))
        return tuple(
            Relation(
                atoms,
                rules,
                _degree_scale(atoms, num_atoms, like),
                _degree_scale(rules, num_rules, like),
            )
            for atoms, rules in incidences
        )

    def forward(
        self, features: Tensor, hidden: Tensor, relations: tuple[Relation, ...]
    ) -> Tensor:
        # The logical channels share weights and exchange messages independently.
        atoms = torch.tanh(self.atom_encoder(features) + hidden)
        atom_messages = self.atom_to_rule(atoms).chunk(3, dim=-1)
        rule_inputs = [
            _aggregate(messages, relation.atoms, relation.rules, relation.rule_scale)
            for relation, messages in zip(relations, atom_messages)
        ]
        rules = torch.tanh(self.rule_update(torch.cat(rule_inputs, dim=-1)))
        rule_messages = self.rule_to_atom(rules).chunk(3, dim=-1)
        atom_inputs = [
            _aggregate(messages, relation.rules, relation.atoms, relation.atom_scale)
            for relation, messages in zip(relations, rule_messages)
        ]
        return torch.tanh(self.atom_update(torch.cat([atoms, *atom_inputs], dim=-1)))


class RecurrentGraphDecision(GraphDecision):
    """Use graph messages to update each atom/channel's temporal state."""

    def __init__(self, hidden_dim: int) -> None:
        super().__init__(hidden_dim)
        self.gru = nn.GRUCell(hidden_dim, hidden_dim)

    def forward(
        self, features: Tensor, hidden: Tensor, relations: tuple[Relation, ...]
    ) -> Tensor:
        messages = super().forward(features, hidden, relations)
        # Atom/channel pairs form the batch. One outer decision is one GRU step.
        next_hidden = self.gru(messages.flatten(0, 1), hidden.flatten(0, 1))
        return next_hidden.reshape_as(hidden)
