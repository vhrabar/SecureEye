#include "RecognitionModels.hpp"

#include "core/ConfigStore.hpp"
#include "system/GuiBackend.hpp"

#include <QDir>
#include <QFileInfo>

#include <algorithm>
#include <array>
#include <span>

namespace secureEye {

namespace {

// Keep in sync with secureEye/src/dlib_models.py
constexpr std::array kDlibFiles{
    "shape_predictor_5_face_landmarks.dat",
    "mmod_human_face_detector.dat",
    "dlib_face_recognition_resnet_model_v1.dat",
};

// Keep in sync with secureEye/src/onnx_models.py
constexpr std::array kOnnxFiles{
    "face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx",
};

auto configValue(const char* section, const char* key) -> QString {
    return ConfigStore::instance()
        ->value(QString::fromLatin1(section), QString::fromLatin1(key))
        .toString()
        .trimmed()
        .toLower();
}

auto allPresent(const QString& directory, const std::span<const char* const> names) -> bool {
    const QDir dir(directory);
    return std::ranges::all_of(
        names, [&dir](const char* name) { return QFileInfo(dir.filePath(QString::fromLatin1(name))).isFile(); });
}

// Same overrides as paths_factory.py, so the dev sandbox looks where the daemon looks.
auto overridable(const char* variable, const QString& fallback) -> QString {
    const QString overridden = qEnvironmentVariable(variable);
    return overridden.isEmpty() ? fallback : overridden;
}

} // namespace

RecognitionModels::RecognitionModels(QObject* parent) : QObject(parent) {
    connect(ConfigStore::instance(), &ConfigStore::valueChanged, this,
            [this](const QString& section, const QString& key) {
                if (section == QLatin1String("core") &&
                    (key == QLatin1String("detector_backend") || key == QLatin1String("pipeline"))) {
                    emit requiredChanged();
                    emit presentChanged();
                    emit canFetchChanged();
                    refresh();
                }
            });
    refresh();
}

auto RecognitionModels::instance() -> RecognitionModels* {
    static RecognitionModels models;
    return &models;
}

auto RecognitionModels::create(QQmlEngine* /*engine*/, QJSEngine* /*scriptEngine*/) -> RecognitionModels* {
    RecognitionModels* const models = instance();
    QJSEngine::setObjectOwnership(models, QJSEngine::CppOwnership);

    return models;
}

auto RecognitionModels::dlibDirectory() -> QString {
    return overridable("SECUREEYE_DLIB_DATA_DIR", QStringLiteral(SECUREEYE_DLIB_DATA_DIR));
}

auto RecognitionModels::onnxDirectory() -> QString {
    return overridable("SECUREEYE_ONNX_MODELS_DIR", QStringLiteral(SECUREEYE_ONNX_MODELS_DIR));
}

auto RecognitionModels::isOnnxRequired() const -> bool {
    return configValue("core", "pipeline") == QLatin1String("onnx");
}

auto RecognitionModels::isDlibRequired() const -> bool {
    return !isOnnxRequired() && configValue("core", "detector_backend") == QLatin1String("dlib");
}

void RecognitionModels::refresh() {
    const bool dlib = allPresent(dlibDirectory(), kDlibFiles);
    const bool onnx = allPresent(onnxDirectory(), kOnnxFiles);

    if (dlib != m_dlibPresent || onnx != m_onnxPresent) {
        m_dlibPresent = dlib;
        m_onnxPresent = onnx;
        emit presentChanged();
        emit canFetchChanged();
    }
}

void RecognitionModels::setBackend(GuiBackend* backend) {
    if (m_backend != nullptr) {
        disconnect(m_backend, nullptr, this, nullptr);
    }
    m_backend = backend;
    if (m_backend == nullptr) {
        return;
    }

    connect(m_backend, &GuiBackend::finished, this, [this](const int id, const QJsonValue& /*data*/) {
        if (id == m_job) {
            finish();
            emit fetched();
        }
    });
    connect(m_backend, &GuiBackend::failed, this,
            [this](const int id, GuiBackend::Error /*error*/, const QString& /*code*/, const QString& message) {
                if (id == m_job) {
                    finish();
                    emit failed(message);
                }
            });
}

void RecognitionModels::fetch() {
    if (!canFetch()) {
        return;
    }
    if (m_backend == nullptr) {
        emit failed(tr("The recognition models can not be downloaded from here."));
        return;
    }

    // fetch-models downloads whatever is missing of both sets
    m_job = m_backend->run(QStringLiteral("fetch-models"), {}, GuiBackend::Privilege::Admin);
    emit busyChanged();
    emit canFetchChanged();
}

void RecognitionModels::finish() {
    m_job = 0;
    emit busyChanged();
    refresh();
    emit canFetchChanged();
}

} // namespace secureEye
