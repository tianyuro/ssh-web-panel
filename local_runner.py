"""本地版启动器：在 127.0.0.1 启动面板后端，不依赖远程服务器。"""
import os
import threading


def _prepare_env(data_dir):
    if not data_dir:
        data_dir = os.environ.get('PANEL_DATA_DIR')
    if not data_dir:
        data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'local-data')
    os.makedirs(data_dir, exist_ok=True)
    os.environ['PANEL_LOCAL_MODE'] = '1'
    os.environ['PANEL_DATA_DIR'] = data_dir
    return data_dir


def create_server(data_dir=None, port=0):
    _prepare_env(data_dir)
    # app.py 在导入时读取本地模式环境变量，所以必须放在 _prepare_env 之后导入。
    import app as panel_app
    from werkzeug.serving import make_server
    return make_server('127.0.0.1', int(port or 0), panel_app.app, threaded=True)


def start_thread(data_dir=None, port=0):
    server = create_server(data_dir, port)
    thread = threading.Thread(
        target=server.serve_forever,
        name='dafeiyu-local-panel',
        daemon=True,
    )
    thread.start()
    return server.server_port


def run_forever(data_dir=None, port=0):
    server = create_server(data_dir, port)
    print(server.server_port, flush=True)
    server.serve_forever()


if __name__ == '__main__':
    run_forever(os.environ.get('PANEL_DATA_DIR'), int(os.environ.get('PANEL_LOCAL_PORT') or '0'))
