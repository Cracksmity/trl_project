from abc import ABC, abstractmethod
import pandas as pd

class Strategy(ABC):
    """
    Interface/Abstract Base Class for all trading strategies in TRL.
    Forces implementation of generate_signals().
    """

    @abstractmethod
    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        """
        Takes historical price data and returns it with a 'signal' column.
        Signal convention: 1 for LONG, -1 for SHORT, 0 for HOLD/FLAT.
        """
        pass
    
    @abstractmethod
    def set_parameters(self, params: dict):
        """
        Update strategy parameters dynamically (used by Optimizer).
        """
        pass
