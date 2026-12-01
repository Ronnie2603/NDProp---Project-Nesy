import unittest
from unittest.mock import patch

import torch

from ndprop import NDProp, get_stable_models, resolve_clingo_command
from ndprop.decision import GraphDecision


EMPTY_EDGES = torch.empty(2, 0, dtype=torch.long)


class GraphDecisionTests(unittest.TestCase):
    def test_isolated_atom_with_no_rules(self):
        model = NDProp(num_iters=1, hidden_dim=4, tnorm="godel")
        empty = torch.empty(0, dtype=torch.long)
        probs = model(torch.zeros(1), empty, empty, empty, 1, 0)
        torch.testing.assert_close(probs, torch.zeros(1))

    def test_head_decision_depends_on_whether_its_body_is_positive_or_negative(self):
        controller = GraphDecision(hidden_dim=1)
        with torch.no_grad():
            for parameter in controller.parameters():
                parameter.zero_()
            controller.atom_encoder.weight[0, 0] = 1
            controller.atom_to_rule.weight[:, 0] = torch.tensor([1, 2, 3])
            controller.rule_update.weight.fill_(1)
            controller.rule_to_atom.weight.fill_(1)
            controller.atom_update.weight[0, -1] = 1

        body = torch.tensor([[0], [0]])
        head = torch.tensor([[0], [1]])
        features = torch.zeros(3, 1, 3)
        features[0, 0, 0] = 0.5
        hidden = torch.zeros(3, 1, 1)
        positive = controller.prepare_relations(body, EMPTY_EDGES, head, 3, 1, features)
        negative = controller.prepare_relations(EMPTY_EDGES, body, head, 3, 1, features)
        positive_state = controller(features, hidden, positive)
        negative_state = controller(features, hidden, negative)
        self.assertGreater(negative_state[1].item(), positive_state[1].item())
        self.assertGreater(positive_state[1].item(), 0)
        self.assertEqual(positive_state[2].item(), 0)
        self.assertEqual(negative_state[2].item(), 0)

    def test_decisions_are_equivariant_to_atom_and_rule_renumbering(self):
        torch.manual_seed(7)
        model = NDProp(num_iters=3, hidden_dim=8, logical_dimension=2, tnorm="godel")
        pos = torch.tensor([[0], [2]])
        neg = torch.tensor([[0, 1, 1], [1, 0, 3]])
        head = torch.tensor([[0, 1, 2, 3, 4], [0, 1, 2, 2, 3]])
        p0 = torch.zeros(4)
        facts = torch.tensor([False, False, False, False, True])
        fact_values = torch.tensor([0.6])
        hidden = torch.rand(1, 4, 8)
        atom_order = torch.tensor([2, 0, 3, 1])
        rule_order = torch.tensor([4, 3, 1, 0, 2])
        atom_index = atom_order.argsort()
        rule_index = rule_order.argsort()
        with torch.no_grad():
            probs, debug = model(
                p0, pos, neg, head, 4, 5, fact_mask=facts, fact_values=fact_values,
                initial_hidden=hidden, return_debug=True,
            )
            permuted_probs, permuted_debug = model(
                p0[atom_order],
                torch.stack((atom_index[pos[0]], rule_index[pos[1]])),
                torch.stack((atom_index[neg[0]], rule_index[neg[1]])),
                torch.stack((rule_index[head[0]], atom_index[head[1]])),
                4, 5, fact_mask=facts[rule_order], fact_values=fact_values,
                initial_hidden=hidden[:, atom_order], return_debug=True,
            )
        torch.testing.assert_close(permuted_probs, probs[atom_order])
        torch.testing.assert_close(permuted_debug["decision_logits"], debug["decision_logits"][atom_order])

    def test_batched_decisions_match_separate_programs_and_train(self):
        torch.manual_seed(7)
        model = NDProp(
            num_iters=3, hidden_dim=8, logical_dimension=2, tnorm="godel",
            decision_normalization="program", use_convergence=False,
        )
        # Two disconnected default-negation cycles with distinct batch spans.
        neg2 = torch.tensor([[1, 0], [0, 1]])
        neg3 = torch.tensor([[2, 0, 1], [0, 1, 2]])
        head2 = torch.arange(2).repeat(2, 1)
        head3 = torch.arange(3).repeat(2, 1)
        hidden = torch.rand(1, 5, 8)
        batch, debug = model(
            torch.zeros(5), EMPTY_EDGES,
            torch.cat((neg2, neg3 + 2), dim=1), torch.cat((head2, head3 + 2), dim=1), 5, 5,
            atom_ptr=torch.tensor([0, 2, 5]), initial_hidden=hidden, return_debug=True,
        )
        with torch.no_grad():
            first, first_debug = model(
                torch.zeros(2), EMPTY_EDGES, neg2, head2, 2, 2,
                initial_hidden=hidden[:, :2], return_debug=True,
            )
            second, second_debug = model(
                torch.zeros(3), EMPTY_EDGES, neg3, head3, 3, 3,
                initial_hidden=hidden[:, 2:], return_debug=True,
            )
        torch.testing.assert_close(batch, torch.cat((first, second)))
        torch.testing.assert_close(
            debug["decision_logits"],
            torch.cat((first_debug["decision_logits"], second_debug["decision_logits"])),
        )
        batch[0].backward()
        for layer in (model.decision_gnn.atom_to_rule, model.decision_gnn.rule_to_atom):
            self.assertGreater(layer.weight.grad.abs().sum().item(), 0)

    def test_hybrid_carries_each_slots_gru_state_between_decisions(self):
        torch.manual_seed(7)
        model = NDProp(
            controller="gnn-rnn", num_iters=3, hidden_dim=8, logical_dimension=2,
            tnorm="godel", use_convergence=False,
        )
        encoder = GraphDecision(8)
        hybrid = model.decision_gnn
        encoder.load_state_dict({key: hybrid.state_dict()[key] for key in encoder.state_dict()})
        initial = torch.rand(1, 4, 8, requires_grad=True)
        steps = []
        with hybrid.register_forward_hook(lambda _, inputs, out: steps.append((inputs, out))):
            probs, debug = model(
                torch.zeros(2), EMPTY_EDGES, torch.tensor([[1, 0], [0, 1]]),
                torch.arange(2).repeat(2, 1), 2, 2, initial_hidden=initial, return_debug=True,
            )

        self.assertEqual(len(steps), 3)
        with torch.no_grad():
            state = initial.reshape(2, 2, 8)
            for (features, previous, relations), output in steps:
                torch.testing.assert_close(previous, state)
                messages = encoder(features, state, relations)
                # Reference calculation advances each atom and logical channel separately.
                state = torch.stack([
                    hybrid.gru(message, slot)
                    for message, slot in zip(messages.flatten(0, 1), state.flatten(0, 1))
                ]).reshape_as(previous)
                torch.testing.assert_close(output, state)
            torch.testing.assert_close(debug["decision_logits"], model.decision_head(state).squeeze(-1))

        probs[0].backward()
        for weight in (hybrid.atom_to_rule.weight, hybrid.rule_to_atom.weight,
                       hybrid.gru.weight_ih, hybrid.gru.weight_hh, initial):
            self.assertGreater(weight.grad.abs().sum().item(), 0)

    def test_binary_decision_with_converged_propagation_yields_a_stable_model(self):
        model = NDProp(num_iters=1, hidden_dim=4, tnorm="godel")
        neg = torch.tensor([[1, 0], [0, 1]])
        head = torch.arange(2).repeat(2, 1)
        decision = torch.tensor([[-torch.inf], [torch.inf]])
        real_decision = model._decision_logits

        def binary_decision(*args, **kwargs):
            _, hidden = real_decision(*args, **kwargs)
            return decision, hidden

        with patch.object(model, "_decision_logits", side_effect=binary_decision):
            probs = model(torch.zeros(2), EMPTY_EDGES, neg, head, 2, 2)
        torch.testing.assert_close(probs, torch.tensor([1.0, 0.0]))
        candidate = [atom for atom, prob in zip(("p", "q"), probs) if prob == 1]
        stable_models = get_stable_models(
            resolve_clingo_command(None), program_text="p :- not q.\nq :- not p.\n"
        )
        self.assertIn(candidate, stable_models)
