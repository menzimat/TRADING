import unittest

from trading_app.models.order import OrderType, Side
from trading_app.models.trade_instruction import TradeInstruction
from trading_app.services.price_calculator import PriceCalculator
from trading_app.trading_config import OffsetUnits, PriceBasis


class PricePrecisionTests(unittest.TestCase):
    def test_sub_dollar_prices_keep_four_decimals_and_use_four_decimal_ticks(self):
        instruction = TradeInstruction(
            symbol="PENNY",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            price_basis=PriceBasis.ASK,
            offset_units=OffsetUnits.TICKS,
            offset_value=1,
            ask=0.1234,
        )

        calculation = PriceCalculator.calculate(instruction)

        self.assertEqual(calculation.order_price, 0.1235)
        self.assertEqual(PriceCalculator.round_price(0.123456), 0.1235)

    def test_manual_sub_dollar_price_is_rounded_to_supported_precision(self):
        instruction = TradeInstruction(
            symbol="PENNY",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            manual_order_price=0.123456,
        )

        self.assertEqual(PriceCalculator.calculate(instruction).order_price, 0.1235)

    def test_unsupported_offset_error_names_bad_units_without_name_error(self):
        with self.assertRaisesRegex(ValueError, "Unsupported offset units"):
            PriceCalculator._offset_amount(1.0, 1.0, object())


if __name__ == "__main__":
    unittest.main()
