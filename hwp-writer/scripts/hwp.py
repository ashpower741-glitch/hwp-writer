"""hwp-writer 실행기. 어떤 파이썬으로 불러도 되고, 필요한 라이브러리는 사용자 폴더의 전용 환경에 둔다.

  python hwp.py setup      처음 한 번: 전용 환경을 만들고 한글이 되는지 확인
  python hwp.py show …     나머지 명령은 cli.py 가 맡는다
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get('HWP_WRITER_HOME') or os.path.join(os.path.expanduser('~'), '.hwp-writer')
PY = os.path.join(DATA, 'venv', 'Scripts', 'python.exe')
DONE = os.path.join(DATA, 'venv', 'ready.txt')
WANT = os.path.join(HERE, 'requirements.txt')


def wanted():
    with open(WANT, encoding='utf-8') as f:
        return f.read()


def ready():
    try:
        with open(DONE, encoding='utf-8') as f:
            return os.path.exists(PY) and f.read() == wanted()
    except OSError:
        return False


def has_hangul():
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r'HWPFrame.HwpObject\CLSID'))
        return True
    except OSError:
        return False


def setup():
    if sys.version_info < (3, 10):
        sys.exit(f'오류: 파이썬 3.10 이상이 필요합니다. 지금은 {sys.version.split()[0]} 입니다. https://www.python.org/downloads/ 에서 받으세요.')
    if not has_hangul():
        sys.exit('오류: 이 PC에서 한컴오피스 한글을 찾지 못했습니다. 한글 2020 이상을 설치하고 한 번 실행한 뒤 다시 해 주세요. (무료 뷰어로는 안 됩니다)')
    if not ready():
        print(f'전용 환경을 만듭니다: {os.path.dirname(os.path.dirname(PY))}', flush=True)
        for c in ([sys.executable, '-m', 'venv', os.path.join(DATA, 'venv')],
                  [PY, '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-r', WANT]):
            if subprocess.call(c):
                sys.exit('오류: 준비하지 못했습니다. 인터넷 연결을 확인하고 다시 해 주세요.')
        with open(DONE, 'w', encoding='utf-8') as f:
            f.write(wanted())
    return run(['selftest'])


def run(args):
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', HWP_WRITER_HOME=DATA)
    return subprocess.call([PY, os.path.join(HERE, 'cli.py')] + args, env=env)


if __name__ == '__main__':
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding='utf-8')
    if sys.platform != 'win32':
        sys.exit('오류: 한글이 설치된 윈도우 PC에서만 쓸 수 있습니다. 웹이나 클라우드에서 도는 AI가 아니라, 그 PC에서 명령을 실행하는 AI(예: Claude 데스크톱 앱의 Code)에서 쓰세요.')
    if sys.argv[1:2] == ['setup']:
        sys.exit(setup())
    if not ready():
        sys.exit(f'오류: 처음 한 번 준비가 필요합니다.\n  "{sys.executable}" "{os.path.abspath(__file__)}" setup')
    sys.exit(run(sys.argv[1:]))
