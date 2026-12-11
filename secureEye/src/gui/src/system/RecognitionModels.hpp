#ifndef SECUREEYE_RECOGNITIONMODELS_HPP
#define SECUREEYE_RECOGNITIONMODELS_HPP

#include <QObject>
#include <QQmlEngine>
#include <QString>

class QJSEngine;

namespace secureEye {

class GuiBackend;

// The downloaded files recognition needs: the dlib data files (detector_backend = dlib) and the ONNX models
// (pipeline = onnx). Packages ship neither, so `secureEye fetch-models` downloads both through GuiBackend (pkexec).
// Presence is checked on disk: both directories are world-readable.
class RecognitionModels : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    // What the configured pipeline needs: the dlib files under pipeline = legacy with detector_backend = dlib,
    // the ONNX models under pipeline = onnx, nothing for mediapipe.
    Q_PROPERTY(bool dlibRequired READ isDlibRequired NOTIFY requiredChanged)
    Q_PROPERTY(bool onnxRequired READ isOnnxRequired NOTIFY requiredChanged)
    Q_PROPERTY(bool required READ isRequired NOTIFY requiredChanged)
    // Every file of the set is on disk
    Q_PROPERTY(bool dlibPresent READ isDlibPresent NOTIFY presentChanged)
    Q_PROPERTY(bool onnxPresent READ isOnnxPresent NOTIFY presentChanged)
    // Everything the configured pipeline needs is on disk
    Q_PROPERTY(bool present READ isPresent NOTIFY presentChanged)
    Q_PROPERTY(bool busy READ isBusy NOTIFY busyChanged)
    // Only worth offering the download when the configured pipeline is missing something.
    Q_PROPERTY(bool canFetch READ canFetch NOTIFY canFetchChanged)
    Q_PROPERTY(QString dlibDirectory READ dlibDirectory CONSTANT)
    Q_PROPERTY(QString onnxDirectory READ onnxDirectory CONSTANT)

public:
    static auto instance() -> RecognitionModels*;
    static auto create(QQmlEngine* engine, QJSEngine* scriptEngine) -> RecognitionModels*;

    [[nodiscard]] auto isDlibRequired() const -> bool;
    [[nodiscard]] auto isOnnxRequired() const -> bool;
    [[nodiscard]] auto isRequired() const -> bool {
        return isDlibRequired() || isOnnxRequired();
    }
    [[nodiscard]] auto isDlibPresent() const -> bool {
        return m_dlibPresent;
    }
    [[nodiscard]] auto isOnnxPresent() const -> bool {
        return m_onnxPresent;
    }
    [[nodiscard]] auto isPresent() const -> bool {
        return (!isDlibRequired() || m_dlibPresent) && (!isOnnxRequired() || m_onnxPresent);
    }
    [[nodiscard]] auto isBusy() const -> bool {
        return m_job != 0;
    }
    [[nodiscard]] auto canFetch() const -> bool {
        return !isPresent() && !isBusy();
    }
    [[nodiscard]] static auto dlibDirectory() -> QString;
    [[nodiscard]] static auto onnxDirectory() -> QString;

    void setBackend(GuiBackend* backend);

    Q_INVOKABLE void fetch();
    // Checks both directories again, e.g. after the files were fetched from a terminal.
    Q_INVOKABLE void refresh();

signals:
    void requiredChanged();
    void presentChanged();
    void busyChanged();
    void canFetchChanged();
    void fetched();
    void failed(const QString& message);

private:
    // Private so QML has to use create(); see ConfigStore.
    explicit RecognitionModels(QObject* parent = nullptr);

    void finish();

    GuiBackend* m_backend = nullptr;
    int m_job = 0;
    bool m_dlibPresent = false;
    bool m_onnxPresent = false;
};

} // namespace secureEye

#endif // SECUREEYE_RECOGNITIONMODELS_HPP
