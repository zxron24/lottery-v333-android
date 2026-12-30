plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}
val ciEmulatorBuild = providers.gradleProperty("ciEmulator").orNull == "true"

android {
    namespace = "com.zxron24.lottery"
    compileSdk = 35
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    defaultConfig {
        applicationId = "com.zxron24.lottery.v3333"
        minSdk = 24
        targetSdk = 35
        versionCode = 1
        versionName = "3.3.3"
        ndk { abiFilters += if (ciEmulatorBuild) listOf("arm64-v8a", "x86_64") else listOf("arm64-v8a") }
    }
}
chaquopy {
    defaultConfig {
        version = "3.10"
        pip {
            install("numpy==1.23.3")
            install("scipy==1.8.1")
            install("scikit-learn==1.3.2")
        }
    }
}
