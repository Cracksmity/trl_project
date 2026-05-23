import pytest

pytestmark = pytest.mark.integration


def test_api():
    print("Testing /api/ingest...")
    import urllib.request
    import urllib.parse
    import json
    import os
    
    boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
    
    # 1. Test Ingestion
    ingest_body = [
        f"--{boundary}".encode('utf-8'),
        b'Content-Disposition: form-data; name="source_type"',
        b'',
        b'LOCAL_CSV',
        f"--{boundary}".encode('utf-8'),
        b'Content-Disposition: form-data; name="ticker"',
        b'',
        b'BTCUSDT'
    ]
    
    file_content = open('data/dummy_internal.csv', 'rb').read()
    ingest_body.extend([
        f"--{boundary}".encode('utf-8'),
        b'Content-Disposition: form-data; name="files"; filename="dummy_internal.csv"',
        b'Content-Type: text/csv',
        b'',
        file_content,
        f"--{boundary}--".encode('utf-8'), b''
    ])
    
    req_ingest = urllib.request.Request("http://127.0.0.1:8000/api/ingest", data=b'\r\n'.join(ingest_body), headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    
    try:
        with urllib.request.urlopen(req_ingest) as response:
            res_json = json.loads(response.read().decode())
            print("Ingestion Result:", res_json)
    except Exception as e:
        print("Ingestion Test failed:", e)
        return

    print("\nTesting /api/backtest with GA and Cache...")
    # 2. Test Backtest (No file uploaded, should use Cache)
    data = {
        'strategy_code': """class CustomStrategy(Strategy):
    def __init__(self, short_window=50, long_window=200):
        self.short_window = short_window
        self.long_window = long_window
        
    def generate_signals(self, data):
        df = data.copy()
        df['short_ma'] = df['close'].rolling(window=self.short_window).mean()
        df['long_ma'] = df['close'].rolling(window=self.long_window).mean()
        df['signal'] = 0
        df.loc[df['short_ma'] > df['long_ma'], 'signal'] = 1
        df.loc[df['short_ma'] <= df['long_ma'], 'signal'] = -1
        return df
        
    def set_parameters(self, params):
        self.short_window = params.get('short_window', self.short_window)
        self.long_window = params.get('long_window', self.long_window)
""",
        'train_ratio': 0.75,
        'mode': 'OPTIMIZE',
        'initial_capital': 10000.0,
        'opt_short_min': 10,
        'opt_short_max': 30,
        'opt_long_min': 35,
        'opt_long_max': 60,
        'fee_rate': 0.001,
        'stop_loss_pct': 0.0,
        'take_profit_pct': 0.0,
        'optimization_algo': 'GA',
        'objective_metric': 'Sharpe Ratio',
        'opt_iterations': 3,
        'early_stopping_rounds': 0
    }
    
    bt_body = []
    for key, value in data.items():
        bt_body.extend([
            f"--{boundary}".encode('utf-8'),
            f'Content-Disposition: form-data; name="{key}"'.encode('utf-8'),
            b'',
            str(value).encode('utf-8')
        ])
    bt_body.extend([f"--{boundary}--".encode('utf-8'), b''])
    
    req_bt = urllib.request.Request("http://127.0.0.1:8000/api/backtest", data=b'\r\n'.join(bt_body), headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    
    try:
        with urllib.request.urlopen(req_bt) as response:
            res_json = json.loads(response.read().decode())
            if res_json.get("success"):
                print("Backtest successful!")
                print("Metrics:", res_json.get("metrics"))
            else:
                print("Backtest failed:", res_json)
    except Exception as e:
        print("API Test failed:", e)

if __name__ == '__main__':
    test_api()
