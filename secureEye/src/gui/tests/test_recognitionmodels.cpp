#include "core/ConfigStore.hpp"
#include "system/RecognitionModels.hpp"

#include <QDir>
#include <QFile>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>

using secureEye::ConfigStore;
using secureEye::RecognitionModels;

namespace {

void touch(const QString& path) {
    QFile file(path);
    QVERIFY(file.open(QIODevice::WriteOnly));
}

} // namespace

class TestRecognitionModels : public QObject {
    Q_OBJECT

private slots:
    void initTestCase() {
        QVERIFY(m_dir.isValid());
        QVERIFY(QDir(m_dir.path()).mkpath(QStringLiteral("dlib")));
        QVERIFY(QDir(m_dir.path()).mkpath(QStringLiteral("onnx")));
        m_config = m_dir.filePath(QStringLiteral("config.ini"));
        QFile file(m_config);
        QVERIFY(file.open(QIODevice::WriteOnly));
        file.write("[core]\npipeline = legacy\ndetector_backend = mediapipe\n");
        file.close();
        // ConfigStore and RecognitionModels are singletons that read these once
        qputenv("SECUREEYE_CONFIG", m_config.toLocal8Bit());
        qputenv("SECUREEYE_DLIB_DATA_DIR", m_dir.filePath(QStringLiteral("dlib")).toLocal8Bit());
        qputenv("SECUREEYE_ONNX_MODELS_DIR", m_dir.filePath(QStringLiteral("onnx")).toLocal8Bit());
    }

    void init() {
        for (const char* sub : {"dlib", "onnx"}) {
            QDir dir(m_dir.filePath(QString::fromLatin1(sub)));
            for (const QString& name : dir.entryList(QDir::Files)) {
                QVERIFY(dir.remove(name));
            }
        }
        ConfigStore::instance()->set(QStringLiteral("core"), QStringLiteral("pipeline"), QStringLiteral("legacy"));
        ConfigStore::instance()->set(QStringLiteral("core"), QStringLiteral("detector_backend"),
                                     QStringLiteral("mediapipe"));
        RecognitionModels::instance()->refresh();
    }

    void mediapipeNeedsNothing() {
        auto* models = RecognitionModels::instance();

        QVERIFY(!models->isRequired());
        QVERIFY(models->isPresent());
        QVERIFY(!models->canFetch());
    }

    void dlibBackendNeedsTheDataFiles() {
        auto* models = RecognitionModels::instance();
        QSignalSpy required(models, &RecognitionModels::requiredChanged);

        ConfigStore::instance()->set(QStringLiteral("core"), QStringLiteral("detector_backend"),
                                     QStringLiteral("dlib"));

        QVERIFY(required.count() > 0);
        QVERIFY(models->isDlibRequired());
        QVERIFY(!models->isOnnxRequired());
        QVERIFY(!models->isPresent());
        QVERIFY(models->canFetch());

        for (const char* name : {"shape_predictor_5_face_landmarks.dat", "mmod_human_face_detector.dat",
                                 "dlib_face_recognition_resnet_model_v1.dat"}) {
            touch(QDir(RecognitionModels::dlibDirectory()).filePath(QString::fromLatin1(name)));
        }
        models->refresh();

        QVERIFY(models->isDlibPresent());
        QVERIFY(models->isPresent());
        QVERIFY(!models->canFetch());
    }

    void onnxPipelineNeedsTheModelsAndNotDlib() {
        auto* models = RecognitionModels::instance();
        // detector_backend is a legacy key; under onnx it does not ask for the dlib files
        ConfigStore::instance()->set(QStringLiteral("core"), QStringLiteral("detector_backend"),
                                     QStringLiteral("dlib"));
        QSignalSpy present(models, &RecognitionModels::presentChanged);

        ConfigStore::instance()->set(QStringLiteral("core"), QStringLiteral("pipeline"), QStringLiteral("onnx"));

        QVERIFY(present.count() > 0);
        QVERIFY(models->isOnnxRequired());
        QVERIFY(!models->isDlibRequired());
        QVERIFY(!models->isPresent());
        QVERIFY(models->canFetch());

        touch(QDir(RecognitionModels::onnxDirectory()).filePath(QStringLiteral("face_detection_yunet_2023mar.onnx")));
        models->refresh();
        // one of two is still missing
        QVERIFY(!models->isOnnxPresent());

        touch(QDir(RecognitionModels::onnxDirectory()).filePath(QStringLiteral("face_recognition_sface_2021dec.onnx")));
        models->refresh();

        QVERIFY(models->isOnnxPresent());
        QVERIFY(models->isPresent());
        QVERIFY(!models->canFetch());
    }

    void fetchWithoutABackendFails() {
        auto* models = RecognitionModels::instance();
        ConfigStore::instance()->set(QStringLiteral("core"), QStringLiteral("pipeline"), QStringLiteral("onnx"));
        QSignalSpy failed(models, &RecognitionModels::failed);

        models->fetch();

        QCOMPARE(failed.count(), 1);
        QVERIFY(!models->isBusy());
    }

private:
    QTemporaryDir m_dir;
    QString m_config;
};

QTEST_GUILESS_MAIN(TestRecognitionModels)
#include "test_recognitionmodels.moc"
