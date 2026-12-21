import unittest
from unittest.mock import patch, MagicMock, call
import app

class Test(unittest.TestCase):
    def setUp(self):
        self.cam, self.voice = MagicMock(), MagicMock()
        self.cam.poll.return_value = self.voice.poll.return_value = None
        self.p = patch('app.subprocess.Popen', side_effect=[self.cam, self.voice]).start()
        self.stop = patch('app.stop').start()
        self.stop.is_set.return_value = False
        self.stop.wait.side_effect = [False,False,True]
        self.ready = patch('app.ready',side_effect=[False, True]).start()
        self.addCleanup(patch.stopall)

    def test_start(self):
        app.main()
        self.assertEqual(self.ready.call_count, 2)
        self.assertEqual(self.p.call_count, 2)
        self.cam.send_signal.assert_called_once_with(app.signal.SIGINT)
        self.voice.send_signal.assert_called_once_with(app.signal.SIGTERM)

    def test_camera_fault(self):
        self.cam.poll.return_value = 1
        self.assertRaises(RuntimeError,app.main)
        self.assertEqual(self.p.call_count,1)

    def test_voice_fault(self):
        self.stop.wait.side_effect = [False]*3
        self.voice.poll.return_value = 1
        self.assertRaises(RuntimeError,app.main)
        self.cam.wait.assert_called_once()

    def test_stop_before_ready(self):
        self.stop.wait.side_effect = [False,True]
        self.stop.is_set.return_value = True
        app.main()
        self.assertEqual(self.p.call_count,1)
        self.cam.wait.assert_called_once()

class Health(unittest.TestCase):
    @patch('app.HTTPConnection')
    def test_health(self, http):
        response = http.return_value.getresponse.return_value
        response.status = 200
        for body, expected in [(b'{}', False),(b'{"fps":0,"status":"success"}',False),
                               (b'{"fps":30,"status":"success"}',True)]:
            response.read.return_value = body
            self.assertEqual(app.ready(),expected)
            self.assertEqual(http.return_value.request.call_args.args[1],'/tool/detect_blocks')

if __name__ == '__main__':
    unittest.main()
