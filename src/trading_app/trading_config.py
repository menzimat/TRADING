"""
trading_config.py

Loads trading.yaml.

Convenience methods allow for:
cfg.templates["buy_limit"]

cfg.hotkeys["ctrl+b"]

cfg.price_offsets["default"]

cfg.defaults["tif"]

"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING
from pathlib import Path
import yaml
from trading_app.models.order import (
    Side,
    OrderType,
    TimeInForce,
    TrailingOffsetType,
)

from enum import Enum
from copy import deepcopy

if TYPE_CHECKING:
    from trading_app.services.trade_sound import (
        ToneSettings,
        TradeSoundSettings,
    )

# ---------------------------------------------------------
# Trading configuration enums
# ---------------------------------------------------------

class QuantityType(str, Enum):

    FIXED = "fixed"

    RISK = "risk"

    DOLLARS = "dollars"

    PERCENT = "percent"


class PriceBasis(str, Enum):

    BID = "bid"

    ASK = "ask"

    LAST = "last"

    MARKET = "market"


class OffsetUnits(str, Enum):

    DOLLARS = "dollars"

    PERCENT = "percent"

    TICKS = "ticks"


@dataclass(slots=True)
class ResolvedPriceOffset:
    value: float
    units: str          # dollars | percent | ticks

# ---------------------------------------------------------
# Quantity
# ---------------------------------------------------------

@dataclass(frozen=True)
class QuantityDefinition:

    type: QuantityType          # fixed | risk | percent

    value: int


# ---------------------------------------------------------
# Price
# ---------------------------------------------------------

@dataclass(frozen=True)
class PriceDefinition:

    basis: PriceBasis         # ask | bid | market

    offset: Optional[str] = None


@dataclass(frozen=True)
class TrailingPriceDefinition:

    type: TrailingOffsetType  # dollars | percent

    value: float


# ---------------------------------------------------------
# Named offsets
# ---------------------------------------------------------

@dataclass(frozen=True)
class OffsetDefinition:

    value: float

    units: OffsetUnits         # dollars | ticks | percent


# ---------------------------------------------------------
# Trading defaults
# ---------------------------------------------------------



@dataclass(frozen=True)
class TradingDefaults:
    side: Side
    account: str
    quantity: QuantityDefinition
    tif: TimeInForce
    order_type: OrderType
    price_basis: PriceBasis
    price_offset: str
    


# ---------------------------------------------------------
# Templates
# ---------------------------------------------------------

@dataclass(frozen=True)
class TemplateDefinition:

    #
    # Action templates
    #

    action: Optional[str] = None

    #
    # Order templates
    #

    side: Optional[Side] = None

    order_type: Optional[OrderType] = None

    quantity: Optional[QuantityDefinition] = None

    price: Optional[PriceDefinition] = None

    # The trigger price for STOP and STOP_LIMIT orders. It uses the same
    # quote-basis/offset calculation as the execution price.
    stop_price: Optional[PriceDefinition] = None

    # Schwab trailing stops use an offset rather than a fixed stopPrice.
    trailing_price: Optional[TrailingPriceDefinition] = None

    tif: Optional[TimeInForce] = None

@dataclass(frozen=True)
class ChartSettings:
    buy_color: str = "green"
    sell_color: str = "red"
    indicators: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Level2Settings:
    levels_per_side: int = 20
    elevated_multiple: float = 1.5
    significant_multiple: float = 2.0
    exceptional_multiple: float = 3.0
    imbalance_samples: int = 12
    level2_tier_colors: tuple[str, ...] = ()


@dataclass(frozen=True)
class TradingConfig:

    defaults: TradingDefaults
    price_offsets: dict[str, OffsetDefinition]
    hotkeys: dict[str, str]
    templates: dict[str, TemplateDefinition]
    sounds: TradeSoundSettings
    charts: ChartSettings = field(default_factory=ChartSettings)
    level2: Level2Settings = field(default_factory=Level2Settings)

    def get_hotkey(self, key: str) -> dict | None:
        return self.config["hotkeys"].get(key)

    def get_template(self, name: str) -> dict | None:
        return self.config["templates"].get(name)


    def merge_dict(self, base: dict, overrides: dict) -> dict:

        result = deepcopy(base)

        for key, value in overrides.items():

            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                result[key] = self.merge_dict(result[key], value)

            else:
                result[key] = deepcopy(value)

        return result

    @classmethod
    def load(
        cls,
        filename,
    ):

        path = Path(filename)

        if not path.exists():
            raise FileNotFoundError(path)

        with path.open("r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)

        #
        # ---------------------------------------------------------
        # Defaults
        # ---------------------------------------------------------
        #

        defaults_cfg = cfg["defaults"]

        defaults = TradingDefaults(
            side=Side[defaults_cfg["side"].upper()],
            account=defaults_cfg["account"],
            quantity=QuantityDefinition(
                type=QuantityType(
                    defaults_cfg["quantity"]["type"].lower()
                ),
                value=int(
                    defaults_cfg["quantity"]["value"]
                ),
            ),
            tif=TimeInForce[
                defaults_cfg["tif"].upper()
            ],
            order_type=OrderType[
                defaults_cfg["order_type"].upper()
            ],
            price_basis=PriceBasis(
                defaults_cfg["price_basis"].lower()
            ),
            price_offset=defaults_cfg["price_offset"],
        )

        #
        # ---------------------------------------------------------
        # Named price offsets
        # ---------------------------------------------------------
        #

        offsets = {}

        for name, value in cfg["price_offsets"].items():

            offsets[name] = OffsetDefinition(

                value=float(
                    value["value"]
                ),

                units=OffsetUnits(
                    value["units"].lower()
                ),
            )

        #
        # ---------------------------------------------------------
        # Templates
        # ---------------------------------------------------------
        #

        templates = {}

        for name, value in cfg["templates"].items():

            #
            # Action templates
            #

            if "action" in value:

                templates[name] = TemplateDefinition(
                    action=value["action"],
                )

                continue

            templates[name] = TemplateDefinition(

                side=Side[
                    value["side"].upper()
                ],

                order_type=OrderType[
                    value["order_type"].upper()
                ],

                quantity=QuantityDefinition(

                    type=QuantityType(
                        value["quantity"]["type"].lower()
                    ),

                    value=float(
                        value["quantity"]["value"]
                    ),
                ),

                price=PriceDefinition(

                    basis=PriceBasis(
                        value["price"]["basis"].lower()
                    ),

                    offset=value["price"].get(
                        "offset"
                    ),
                ),

                stop_price=(
                    PriceDefinition(
                        basis=PriceBasis(value["stop_price"]["basis"].lower()),
                        offset=value["stop_price"].get("offset"),
                    )
                    if value.get("stop_price") is not None
                    else None
                ),

                trailing_price=(
                    TrailingPriceDefinition(
                        type=TrailingOffsetType[
                            value["trailing_price"]["type"].upper()
                        ],
                        value=float(value["trailing_price"]["value"]),
                    )
                    if value.get("trailing_price") is not None
                    else None
                ),

                tif=TimeInForce[
                    value["tif"].upper()
                ],
            )

        #
        # ---------------------------------------------------------
        # Hotkeys
        # ---------------------------------------------------------
        #

        hotkeys = dict(
            cfg.get("hotkeys", {})
        )
        
        from trading_app.services.trade_sound import (
            ToneSettings,
            TradeSoundSettings,
        )

        sound_cfg = cfg.get("sounds", {})

        buy_cfg = sound_cfg.get("buy", {})
        sell_cfg = sound_cfg.get("sell", {})

        sounds = TradeSoundSettings(
            enabled=bool(
                sound_cfg.get("enabled", True)
            ),

            device=sound_cfg.get("device"),

            sample_rate=int(
                sound_cfg.get("sample_rate", 48000)
            ),

            queue_size=int(
                sound_cfg.get("queue_size", 8)
            ),

            buy=ToneSettings(
                type=str(
                    buy_cfg.get("type", "chime")
                ),

                frequency_hz=float(
                    buy_cfg.get(
                        "frequency_hz",
                        880.0,
                    )
                ),

                frequency2_hz=(
                    float(
                        buy_cfg["frequency2_hz"]
                    )
                    if buy_cfg.get(
                        "frequency2_hz"
                    ) is not None
                    else None
                ),

                duration_ms=float(
                    buy_cfg.get(
                        "duration_ms",
                        120.0,
                    )
                ),

                volume=float(
                    buy_cfg.get(
                        "volume",
                        0.30,
                    )
                ),
            ),

            sell=ToneSettings(
                type=str(
                    sell_cfg.get("type", "boop")
                ),

                frequency_hz=float(
                    sell_cfg.get(
                        "frequency_hz",
                        520.0,
                    )
                ),

                frequency2_hz=(
                    float(
                        sell_cfg["frequency2_hz"]
                    )
                    if sell_cfg.get(
                        "frequency2_hz"
                    ) is not None
                    else None
                ),

                duration_ms=float(
                    sell_cfg.get(
                        "duration_ms",
                        120.0,
                    )
                ),

                volume=float(
                    sell_cfg.get(
                        "volume",
                        0.30,
                    )
                ),
            ),
        )

        #
        # ---------------------------------------------------------
        # Finished configuration
        # ---------------------------------------------------------
        #

        return TradingConfig(
            defaults=defaults,
            price_offsets=offsets,
            hotkeys=hotkeys,
            templates=templates,
            sounds=sounds,
            charts=ChartSettings(
                buy_color=str(
                    cfg.get("charts", {}).get("candle_colors", {}).get("buy", "green")
                ),
                sell_color=str(
                    cfg.get("charts", {}).get("candle_colors", {}).get("sell", "red")
                ),
                indicators=deepcopy(
                    cfg.get("charts", {}).get("indicators", {})
                ),
            ),
            level2=Level2Settings(
                levels_per_side=max(1, int(cfg.get("level2", {}).get("levels_per_side", 20))),
                elevated_multiple=max(1.0, float(cfg.get("level2", {}).get("elevated_multiple", 1.5))),
                significant_multiple=max(1.0, float(cfg.get("level2", {}).get("significant_multiple", 2.0))),
                exceptional_multiple=max(1.0, float(cfg.get("level2", {}).get("exceptional_multiple", 3.0))),
                imbalance_samples=max(2, int(cfg.get("level2", {}).get("imbalance_samples", 12))),
                level2_tier_colors=tuple(cfg.get("level2_tier_colors", ())),
            ),
        )
    
    def resolve_price_offset(self, offset):
        """
        Resolve a template price offset.

        Input may be:

            "default"
            "aggressive"
            "passive"
            "market"

        or

            0.02
            -0.05

        Returns:

            ResolvedPriceOffset(
                value=float,
                units=str
            )
        """

        #
        # Already numeric
        #

        if isinstance(offset, (int, float)):
            return ResolvedPriceOffset(
                value=float(offset),
                units="dollars",
            )

        #
        # Named offset
        #

        if not isinstance(offset, str):
            raise TypeError(
                f"Unsupported offset type: {type(offset)}"
            )

        try:
            cfg = self.price_offsets[offset]
        except KeyError:
            raise ValueError(
                f"Unknown price offset '{offset}'."
            )

        return ResolvedPriceOffset(
            value=float(cfg.value),
            units=cfg.units,
        )
    
    def resolve_quantity_value(
        self,
        quantity_type,
        value,
    ):
        """
        Resolve template quantity.

        Returns a numeric quantity.

        fixed:
            Shares

        percent:
            Percentage of current position

        risk:
            Dollar risk

        """

        #
        # Already numeric
        #

        if isinstance(value, (int, float)):
            return value

        #
        # Future symbolic quantities
        #

        if not isinstance(value, str):
            raise TypeError(
                f"Unsupported quantity value: {value}"
            )

        #
        # Example future aliases
        #

        aliases = {

            "default":
                self.defaults.quantity.value,

            "small":
                100,

            "medium":
                250,

            "large":
                500,

        }

        try:
            return aliases[value]

        except KeyError:

            raise ValueError(
                f"Unknown quantity alias '{value}'."
            )
