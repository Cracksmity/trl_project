import copy
import itertools
import math
import os
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Tuple

import pandas as pd
from core.engine import BacktestEngine
from core.report_generator import ReportGenerator


def _pool_workers() -> int:
    """Bounded thread pool size (UC3 §3.3); CPU-bound work still GIL-limited in CPython."""
    return min(32, (os.cpu_count() or 1) + 4)


def _score_from_metrics(metrics: Dict[str, Any], objective_key: str) -> float:
    """Higher is better for all objectives we expose (including Max Drawdown stored as negative %)."""
    v = metrics.get(objective_key)
    if v is None:
        return -float("inf")
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return -float("inf")
    if not math.isfinite(fv):
        return -float("inf")
    return fv


class BaseOptimizer:
    """
    Abstract Base Class for optimization strategies.
    Implements multi-threading and fitness evaluation.
    """
    def __init__(self, base_engine: BacktestEngine, objective_metric: str = "Total Return", 
                 iterations: int = 50, early_stopping_rounds: int = 0):
        self.base_engine = base_engine
        self.objective_metric = objective_metric
        self.iterations = iterations
        self.early_stopping_rounds = early_stopping_rounds
        self.search_space: Dict[str, Any] = {}
        
    def set_search_space(self, space: Dict[str, Any]):
        self.search_space = space

    def _evaluate_fitness(self, train_data: pd.DataFrame, params: Dict[str, Any]) -> Tuple[Dict[str, Any], float]:
        """
        Thread-safe fitness evaluation. 
        Creates a local engine and strategy instance.
        """
        try:
            local_engine = BacktestEngine(
                data_handler=self.base_engine.data_handler,
                initial_capital=self.base_engine.initial_capital,
                fee_rate=self.base_engine.fee_rate,
                commission_rate=self.base_engine.commission_rate,
                slippage_pct=self.base_engine.slippage_pct,
                funding_rate=self.base_engine.funding_rate,
                stop_loss_pct=self.base_engine.stop_loss_pct,
                take_profit_pct=self.base_engine.take_profit_pct,
                hard_stop_loss_pct=self.base_engine.hard_stop_loss_pct,
                position_size_fraction=self.base_engine.position_size_fraction,
                use_regime_filter=self.base_engine.use_regime_filter,
                regime_ma_window=self.base_engine.regime_ma_window,
            )
            local_strategy = copy.deepcopy(self.base_engine.active_strategy)
            local_engine.set_strategy(local_strategy)
            
            local_engine.run_simulation(train_data, params)
            
            rg = ReportGenerator(local_engine.equity_curve, initial_capital=local_engine.initial_capital, trade_log=local_engine.trade_log)
            metrics = rg.calculate_metrics()

            score = _score_from_metrics(metrics, self.objective_metric)
            return params, score
        except Exception as e:
            return params, -float('inf')

    def optimize(self, train_data: pd.DataFrame) -> Tuple[Dict[str, Any], float]:
        raise NotImplementedError("Subclasses must implement optimize()")

class RandomSearchOptimizer(BaseOptimizer):
    def _sample_parameters(self) -> Dict[str, Any]:
        return {key: random.choice(values) for key, values in self.search_space.items()}

    def optimize(self, train_data: pd.DataFrame) -> Tuple[Dict[str, Any], float]:
        best_params = {}
        best_score = -float('inf')
        no_improvement_count = 0
        
        # Determine combinations to run
        tasks = [self._sample_parameters() for _ in range(self.iterations)]
        
        with ThreadPoolExecutor(max_workers=_pool_workers()) as executor:
            # We map futures manually to maintain order and early stopping logic
            # Actually, to use early stopping, we should submit sequentially in batches or just submit all and cancel.
            # For simplicity, we submit all but break loop if early stopping is hit.
            futures = [executor.submit(self._evaluate_fitness, train_data, p) for p in tasks]
            
            for future in as_completed(futures):
                params, score = future.result()
                if score > best_score:
                    best_score = score
                    best_params = params
                    no_improvement_count = 0
                else:
                    no_improvement_count += 1
                    
                if self.early_stopping_rounds > 0 and no_improvement_count >= self.early_stopping_rounds:
                    print(f"Early stopping triggered after {no_improvement_count} rounds without improvement.")
                    # Cancel remaining
                    for f in futures:
                        f.cancel()
                    break

        return best_params, best_score

class GridSearchOptimizer(BaseOptimizer):
    def optimize(self, train_data: pd.DataFrame) -> Tuple[Dict[str, Any], float]:
        best_params = {}
        best_score = -float('inf')
        
        keys = list(self.search_space.keys())
        values = list(self.search_space.values())
        combinations = [dict(zip(keys, v)) for v in itertools.product(*values)]
        
        # If iterations is set, we can limit grid search (though it's exhaustive by nature)
        if self.iterations > 0:
            combinations = combinations[:self.iterations]

        no_improvement_count = 0
        
        with ThreadPoolExecutor(max_workers=_pool_workers()) as executor:
            futures = [executor.submit(self._evaluate_fitness, train_data, p) for p in combinations]
            
            for future in as_completed(futures):
                params, score = future.result()
                if score > best_score:
                    best_score = score
                    best_params = params
                    no_improvement_count = 0
                else:
                    no_improvement_count += 1
                    
                if self.early_stopping_rounds > 0 and no_improvement_count >= self.early_stopping_rounds:
                    print(f"GridSearch Early stopping triggered.")
                    for f in futures:
                        f.cancel()
                    break

        return best_params, best_score

class GeneticAlgorithmOptimizer(BaseOptimizer):
    def __init__(self, base_engine: BacktestEngine, objective_metric: str = "Total Return", 
                 iterations: int = 10, early_stopping_rounds: int = 0):
        # In GA, 'iterations' represents 'generations'
        super().__init__(base_engine, objective_metric, iterations, early_stopping_rounds)
        self.population_size = 20
        self.mutation_rate = 0.1
        
    def _sample_parameters(self) -> Dict[str, Any]:
        return {key: random.choice(values) for key, values in self.search_space.items()}
        
    def _crossover(self, parent1: Dict[str, Any], parent2: Dict[str, Any]) -> Dict[str, Any]:
        child = {}
        for key in self.search_space.keys():
            child[key] = parent1[key] if random.random() > 0.5 else parent2[key]
        return child
        
    def _mutate(self, individual: Dict[str, Any]) -> Dict[str, Any]:
        for key, values in self.search_space.items():
            if random.random() < self.mutation_rate:
                individual[key] = random.choice(values)
        return individual

    def optimize(self, train_data: pd.DataFrame) -> Tuple[Dict[str, Any], float]:
        best_params = {}
        best_score = -float('inf')
        no_improvement_count = 0
        
        # Initialize population
        population = [self._sample_parameters() for _ in range(self.population_size)]
        
        with ThreadPoolExecutor(max_workers=_pool_workers()) as executor:
            for generation in range(self.iterations):
                # Evaluate fitness concurrently
                futures = {executor.submit(self._evaluate_fitness, train_data, p): p for p in population}
                results = []
                for future in as_completed(futures):
                    params, score = future.result()
                    results.append((score, params))
                    
                # Sort by fitness descending
                results.sort(key=lambda x: x[0], reverse=True)
                
                # Check for new best
                gen_best_score, gen_best_params = results[0]
                if gen_best_score > best_score:
                    best_score = gen_best_score
                    best_params = gen_best_params
                    no_improvement_count = 0
                else:
                    no_improvement_count += 1
                    
                if self.early_stopping_rounds > 0 and no_improvement_count >= self.early_stopping_rounds:
                    print(f"GA Early stopping triggered at generation {generation}.")
                    break
                    
                # Elitism: keep top 20%
                elite_count = max(2, int(self.population_size * 0.2))
                elites = [p for s, p in results[:elite_count]]
                
                # Breed remainder
                new_population = elites[:]
                while len(new_population) < self.population_size:
                    # Tournament selection
                    p1 = max(random.sample(results, 3), key=lambda x: x[0])[1]
                    p2 = max(random.sample(results, 3), key=lambda x: x[0])[1]
                    child = self._crossover(p1, p2)
                    child = self._mutate(child)
                    new_population.append(child)
                    
                population = new_population

        return best_params, best_score
