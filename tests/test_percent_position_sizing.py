import unittest
from pathlib import Path

from trading_app.engine.runtime import Runtime
from trading_app.gui.trade_instruction_panel import TradeInstructionPanel
from trading_app.models.order import OrderType, Side
from trading_app.models.trade_instruction import TradeInstruction
from trading_app.services.price_calculator import PriceCalculator
from trading_app.services.order_factory import OrderFactory
from trading_app.services.trade_instruction_factory import TradeInstructionFactory
from trading_app.trading_config import (
    OffsetUnits,
    PriceBasis,
    QuantityType,
    TradingConfig,
)


class PositionStateEngine:
    scanner_state = object()

    def __init__(self, quantity):
        self.position = type("Position", (), {"quantity": quantity})()

    def get_position(self, symbol, account_hash=None):
        return self.position if symbol == "AAPL" else None


class CapturingOrderFactory:
    def __init__(self):
        self.instruction = None

    def create(self, instruction):
        self.instruction = instruction
        return instruction


class PercentagePositionSizingTests(unittest.TestCase):
    def make_runtime(self, quantity=125):
        return Runtime(
            bus=None,
            streamer=None,
            command_processor=None,
            state_engine=PositionStateEngine(quantity),
        )

    def test_percent_sell_resolves_to_fixed_shares_from_cached_position(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.SELL,
            quantity_type=QuantityType.PERCENT,
            quantity_value=40,
        )

        resolved = self.make_runtime()._resolve_instruction_quantity(instruction)

        self.assertEqual(resolved.quantity_type, QuantityType.FIXED)
        self.assertEqual(resolved.quantity_value, 50)
        self.assertEqual(instruction.quantity_type, QuantityType.PERCENT)
        self.assertEqual(instruction.quantity_value, 40)

    def test_submit_instruction_passes_resolved_share_count_to_order_factory(self):
        order_factory = CapturingOrderFactory()
        runtime = Runtime(
            bus=None,
            streamer=None,
            command_processor=None,
            state_engine=PositionStateEngine(125),
            order_factory=order_factory,
        )
        runtime.submit_order = lambda request: request
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.SELL,
            quantity_type=QuantityType.PERCENT,
            quantity_value=40,
        )

        runtime.submit_instruction(instruction)

        self.assertEqual(order_factory.instruction.quantity_value, 50)
        self.assertEqual(order_factory.instruction.quantity_type, QuantityType.FIXED)

    def test_review_text_uses_resolved_share_count(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.SELL,
            quantity_type=QuantityType.PERCENT,
            quantity_value=40,
        )
        resolved = self.make_runtime().resolve_instruction_quantity(instruction)

        review_text = TradeInstructionPanel._review_text(resolved)

        self.assertIn("Quantity: 50", review_text)
        self.assertNotIn("Quantity: 40", review_text)

    def test_buy_risk_quantity_uses_offset_adjusted_limit_price(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            quantity_type=QuantityType.RISK,
            quantity_value=2000,
            price_basis=PriceBasis.BID,
            offset_units=OffsetUnits.DOLLARS,
            offset_value=0.10,
            bid=10.00,
        )

        resolved = self.make_runtime().resolve_instruction_quantity(instruction)
        limit_price = PriceCalculator.calculate(instruction).order_price

        self.assertEqual(limit_price, 10.10)
        self.assertEqual(resolved.quantity_type, QuantityType.FIXED)
        self.assertEqual(resolved.quantity_value, 198)
        self.assertLessEqual(resolved.quantity_value * limit_price, 2000)
        self.assertGreater((resolved.quantity_value + 1) * limit_price, 2000)
        self.assertEqual(instruction.quantity_type, QuantityType.RISK)
        self.assertEqual(instruction.quantity_value, 2000)

    def test_buy_dollars_quantity_uses_same_offset_adjusted_sizing(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            quantity_type=QuantityType.DOLLARS,
            quantity_value=2000,
            price_basis=PriceBasis.BID,
            offset_units=OffsetUnits.DOLLARS,
            offset_value=0.10,
            bid=10.00,
        )

        PriceCalculator.apply(instruction)
        resolved = self.make_runtime().resolve_instruction_quantity(instruction)
        request = OrderFactory().create(resolved)

        self.assertEqual(resolved.quantity_type, QuantityType.FIXED)
        self.assertEqual(resolved.quantity_value, 198)
        self.assertEqual(request.quantity, 198)
        self.assertEqual(request.order_type, OrderType.LIMIT)
        self.assertEqual(request.limit_price, 10.10)
        self.assertLessEqual(request.quantity * request.limit_price, 2000)

    def test_buy_max_template_submits_shares_within_budget(self):
        config_path = Path(__file__).parents[1] / "cfg" / "trading.yaml"
        config = TradingConfig.load(config_path)
        self.assertEqual(config.hotkeys["ctrl+m"], "buy_max")

        instruction = TradeInstructionFactory(config).create(
            template_name="buy_max",
            symbol="AAPL",
            quote={"bid": 10.00, "ask": 10.02, "last": 10.01},
        )
        resolved = self.make_runtime().resolve_instruction_quantity(instruction)
        request = OrderFactory().create(resolved)

        self.assertEqual(request.limit_price, 10.01)
        self.assertEqual(request.quantity, 199)
        self.assertLessEqual(request.quantity * request.limit_price, 2000)

    def test_buy_risk_market_order_keeps_type_and_sizes_from_market_quote(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.BUY,
            order_type=OrderType.MARKET,
            quantity_type=QuantityType.RISK,
            quantity_value=2000,
            price_basis=PriceBasis.MARKET,
            offset_units=OffsetUnits.DOLLARS,
            offset_value=0.10,
            bid=10.00,
            ask=10.00,
            last=9.99,
        )

        resolved = self.make_runtime().resolve_instruction_quantity(instruction)
        request = OrderFactory().create(resolved)

        self.assertEqual(resolved.quantity_value, 198)
        self.assertEqual(request.order_type, OrderType.MARKET)
        self.assertIsNone(request.limit_price)

    def test_buy_risk_market_order_requires_a_usable_quote(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.BUY,
            order_type=OrderType.MARKET,
            quantity_type=QuantityType.RISK,
            quantity_value=2000,
            price_basis=PriceBasis.MARKET,
        )

        with self.assertRaisesRegex(ValueError, "positive quote-based price"):
            self.make_runtime().resolve_instruction_quantity(instruction)

    def test_buy_risk_quantity_rejects_budget_below_one_share(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            quantity_type=QuantityType.RISK,
            quantity_value=5,
            price_basis=PriceBasis.BID,
            bid=10.00,
        )

        with self.assertRaisesRegex(ValueError, "too small to purchase one share"):
            self.make_runtime().resolve_instruction_quantity(instruction)

    def test_sell_limit_price_is_bid_minus_default_offset(self):
        instruction = TradeInstruction(
            symbol="AAPL",
            side=Side.SELL,
            order_type=OrderType.LIMIT,
            price_basis=PriceBasis.BID,
            offset_units=OffsetUnits.DOLLARS,
            offset_value=0.10,
            bid=25.00,
        )

        calculation = PriceCalculator.calculate(instruction)

        self.assertEqual(calculation.base_price, 25.00)
        self.assertEqual(calculation.offset_amount, -0.10)
        self.assertEqual(calculation.order_price, 24.90)

if __name__ == "__main__":
    unittest.main()
